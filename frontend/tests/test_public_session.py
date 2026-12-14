from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import json
from local_backend import Library
import local_public_desk as desk
import local_public_sources as src
import local_bibliography as catalog
from test_public_literature import XML, DOI

class LiteratureSession(TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.lib=Library(root,[]);key=self.lib.create("合成公开文献")["id"]
        self.scope=(key,self.lib.new_chat(key)["id"])
        self.other=(key,self.lib.new_chat(key)["id"])
        self.file=b"%PDF-local";self.paragraph=src.parse_article(XML,DOI)["paragraphs"][0]["text"]
        self.work=catalog.record("Crossref",DOI,DOI,"Research",["A. Author"],2015,"cc-by")
        self.real_lookup=catalog.lookup
        self.enterContext(patch.object(catalog,"lookup",side_effect=lambda url,service: ({"service":service,"raw":"{}","status":200},[self.work] if service=="Crossref" else [])))
        self.enterContext(patch.object(catalog,"exact",return_value=({"status":200},[self.work])))
        self.fetch=self.enterContext(patch.object(src,"download",side_effect=lambda doi,kind,limit,item=None:({"url":"https://publisher.test","status":200},XML if kind=="manuscript" else self.file)))
        self.enterContext(patch.object(desk,"engine",return_value={"pages":[DOI,self.paragraph],"title":"Research","author":"A. Author"}))
        self.intent=str(uuid4())
        self.query=self.lib.public_search(*self.scope,"如何检验关联？","association","all",self.intent)["id"]
    def include(self):return self.lib.public_screen(*self.scope,self.query,DOI,True,"符合纳入标准")
    def hits(self):return self.lib.public_passages(*self.scope,self.query,DOI,"cohorts")["hits"]
    def add(self,p,claim):
        return self.lib.public_cite(*self.scope,self.query,DOI,p["number"],p["anchor"],claim,"仅为观察性关联")
    def test_t03_crossed_pdf_identity_and_legacy_note(self):
        for first, meta in [(DOI, "10.1000/other"), ("10.1000/other", DOI), ("", DOI)]:
            with self.subTest(first=first,meta=meta), patch.object(desk,"engine",return_value={
                    "firstPageHeader":first, "metadataDoi":meta, "pages":[first,self.paragraph]}):
                with self.assertRaises(ValueError):
                    self.include()
        self.include()
        hit=self.hits()[0]
        note=self.add(hit,self.paragraph)
        key, chat = self.scope
        with self.lib.selected(key) as (project,lease,_), project.transaction(write=True) as db:
            row=db.execute("SELECT meta FROM lit_editions WHERE id=?", (hit["edition"],)).fetchone()
            old=json.loads(row[0]); old.pop("identityCheck")
            db.execute("UPDATE lit_editions SET meta=? WHERE id=?", (json.dumps(old),hit["edition"]))
        reopened=self.lib.public_reopen(key,chat,note["id"])
        self.assertEqual(reopened["status"],"来源待复核")
        self.assertEqual(reopened["passage"]["anchor"],hit["anchor"])

    def test_t19_research_neighbour_reopens_archived_source(self):
        from workbench import study_records
        from types import SimpleNamespace
        self.include()
        hit=self.hits()[0]
        note=self.add(hit,self.paragraph)
        source=dict(noteId=note["id"],edition=hit["edition"],anchor=hit["anchor"],quote=self.paragraph,paperId=DOI)
        with self.lib.selected(self.scope[0]) as (project,lease,_):
            ctx=SimpleNamespace(project_path=project.path,host_project=project,lease=lease,chat_id=self.scope[1])
            received=study_records.located_source(project.path,source,DOI,ctx)
            self.assertEqual(received["pdfSha"],src.digest(self.file))
            self.assertEqual(received["page"],hit["page"])
            self.assertIsNone(study_records.located_source(project.path,source,"10.1/unrelated",ctx))
            ctx.chat_id=self.other[1]
            self.assertIsNone(study_records.located_source(project.path,source,DOI,ctx))

    def test_search_decision_annotation_and_reopen(self):
        self.assertEqual(self.query,self.lib.public_search(*self.scope,"如何检验关联？","association","all",self.intent)["id"])
        self.include();self.include();self.assertEqual(2,self.fetch.call_count)
        hit=self.hits()[0];n=self.add(hit,self.paragraph)
        self.assertEqual("原文支持",n["status"])
        self.assertIn("PDF p. 2",n["reference"])
        again=self.lib.public_reopen(*self.scope,n["id"])
        self.assertEqual(hit,again["passage"])
        self.assertEqual(src.digest(self.file),again["pdfSha"])
        self.assertEqual(n["id"],self.add(hit,self.paragraph)["id"])
        wrong=self.add(hit,"All deposits cause twice as many citations.")
        self.assertEqual("证据不足",wrong["status"])
        self.assertEqual(2,len(self.lib.public_results(*self.scope,self.query)["notes"]))
        with self.assertRaises(KeyError):self.lib.public_reopen(*self.other,n["id"])
        with self.assertRaises(ValueError):self.add(hit|{"anchor":"wrong"},self.paragraph)
        self.lib.public_screen(*self.scope,self.query,DOI,False,"范围有误")
        self.assertEqual("来源待复核",self.lib.public_results(*self.scope,self.query)["notes"][0]["status"])
        with self.assertRaises(ValueError):self.lib.public_reopen(*self.scope,n["id"])
    def test_p0_excerpt_versions_and_coverage(self):
        paragraphs=src.parse_article(XML,DOI)["paragraphs"]
        pages=["DOI: "+DOI,paragraphs[0]["text"],paragraphs[1]["text"]]
        with patch.object(desk,"engine",return_value={"pages":pages}):
            self.include()
            a=self.hits()[0]
            b=self.lib.public_passages(*self.scope,self.query,DOI,"causal relationship")["hits"][0]
            old=[self.add(p,p["text"]) for p in (a,b)]
            changed=XML.replace(b"after adjustment",b"before adjustment")
            with patch.object(src,"download",side_effect=lambda doi,kind,limit,item=None:({"url":"https://publisher.test","status":200},changed if kind=="manuscript" else self.file)):
                self.lib.public_refresh(*self.scope,self.query,DOI,"校订版")
        versions=[self.lib.public_reopen(*self.scope,o["id"]) for o in old]
        self.assertEqual([r["status"] for r in versions],["来源待复核","原文支持"])
        self.assertEqual(versions[0]["passage"]["edition"],a["edition"])
        with self.lib.selected(self.scope[0]) as (pr,lease,_),pr.transaction(write=True) as db:
            journal=[{"service":"OpenAlex","status":200,"rawCount":20,"url":"https://api.openalex.org/works?per_page=20","raw":json.dumps({"meta":{"count":100}})}]
            db.execute("UPDATE lit_queries SET receipts=? WHERE id=?",(json.dumps(journal),self.query))
        coverage=self.lib.public_results(*self.scope,self.query)["current"]["coverage"]
        self.assertEqual(coverage["status"],"partial")
        self.assertEqual(coverage["attempts"][0]["reportedTotal"],100)

    def test_old_uncounted_error_and_missing_doi_are_not_promoted_on_reopen(self):
        journal=[
            {"service":"Crossref","status":200,"rawCount":0,
             "raw":json.dumps({"status":"failed","message":{"items":[],"total-results":0}})},
            {"service":"OpenAlex","status":200,"rawCount":1,
             "raw":json.dumps({"results":[{"doi":None}],"meta":{"count":1}})},
        ]
        with self.lib.selected(self.scope[0]) as (project,_,_),project.transaction(write=True) as db:
            db.execute("UPDATE lit_queries SET receipts=?,works='[]' WHERE id=?",(json.dumps(journal),self.query))
        view=self.lib.public_results(*self.scope,self.query)["current"]
        self.assertEqual(["failed","partial"],[s["state"] for s in view["sources"]])
        self.assertEqual(1,view["sources"][1]["missingDoi"])
        with patch.object(catalog,"lookup",self.real_lookup), patch.object(catalog,"fetch",return_value=(
                {"status":200},b'{"message":{"total-results":0,"items":[]}}')) as fetch:
            retried=self.lib.public_retry(*self.scope,self.query,"Crossref",1)
        fetch.assert_called_once()
        self.assertEqual("complete",retried["sources"][0]["state"])

    def test_provider_error_cannot_masquerade_as_empty_success(self):
        for crossref,openalex in [
            ({"status":"failed","message":{"items":[]}},{"error":"offline","results":[]}),
            ({"message":{"items":{}}},{"results":""}),
            ({"message":{"items":[],"total-results":-1}},{"results":[{"doi":DOI}],"meta":{"count":0}}),
        ]:
            with self.subTest(openalex=openalex), patch.object(catalog,"lookup",self.real_lookup), \
                    patch.object(catalog,"fetch",side_effect=[({"status":200},json.dumps(v).encode()) for v in (crossref,openalex)]):
                current=self.lib.public_search(*self.scope,"coverage","term","all",str(uuid4()))
                self.assertEqual("failed",current["coverage"]["status"])
                self.assertTrue(all(s["error"]=="invalid-catalogue-response" for s in current["sources"]))

    def test_no_doi_and_scope_exclusions_remain_visible_across_retry(self):
        raw={"meta":{"count":"3"},"results":[{"doi":None},{"doi":"10.1234/other"},{"doi":DOI}]}
        with patch.object(catalog,"lookup",self.real_lookup), patch.object(catalog,"fetch",side_effect=[
                ({"status":503},b"unavailable"),({"status":200},json.dumps(raw).encode()),
                ({"status":200},b'{"message":{"total-results":0,"items":[]}}')]) as fetch:
            result=self.lib.public_search(*self.scope,"coverage","term","plos",str(uuid4()))
            self.assertEqual([DOI],[w["doi"] for w in result["works"]])
            self.assertEqual(["failed","partial"],[s["state"] for s in result["sources"]])
            failed=result["sources"][0]
            retry_args=(*self.scope,result["id"],failed["service"],failed["attempt"])
            recovered=self.lib.public_retry(*retry_args)
            self.assertEqual(3,fetch.call_count)
            self.assertEqual(recovered,self.lib.public_retry(*retry_args))
            self.assertEqual(3,fetch.call_count)
        restored=self.lib.public_results(*self.scope,result["id"])["current"]
        self.assertEqual(recovered,restored)
        self.assertEqual("partial",restored["coverage"]["status"])
        cross,alex=restored["sources"]
        self.assertEqual((2,1),(cross["attempt"],alex["attempt"]))
        self.assertEqual(["Crossref","OpenAlex"],[s["source"] for s in restored["coverage"]["attempts"]])
        self.assertEqual(("complete","partial"),(cross["state"],alex["state"]))
        self.assertEqual((3,3,1,1),(alex["reportedTotal"],alex["rawCount"],alex["missingDoi"],alex["outOfScope"]))

    def test_t01_public_results_and_downloaded_receipts(self):
        import subprocess
        cases=[]
        rows=[("empty","complete"),("timeout","partial"),("failed","failed"),("hit","partial"),
              ("missing","partial"),("unreported","unknown")]
        for mode,expected in rows:
            items=[{"doi":None}] if mode=="missing" else ([{"doi":DOI}] if mode=="hit" else [])
            cross={"message":{"items":[]}}
            alex={"results":items}
            if mode!="unreported":
                cross["message"]["total-results"]=0
                alex["meta"]={"count":12 if mode=="hit" else len(items)}
            responses=[
                ({"status":503 if mode in ("timeout","failed") else 200},json.dumps(cross).encode()),
                ({"status":503 if mode=="failed" else 200},json.dumps(alex).encode())]
            with patch.object(catalog,"lookup",self.real_lookup), patch.object(catalog,"fetch",side_effect=responses):
                key=self.lib.public_search(*self.scope,"阶段一问题","fixed query","all",str(uuid4()))["id"]
            current=self.lib.public_results(*self.scope,key)["current"]
            self.assertEqual(current["coverage"]["status"],expected)
            cases.append(current)
        js=r"""
const fs=require("fs"), vm=require("vm"), assert=require("assert/strict");
(async()=>{
  let downloaded;
  const h=(type,props,...children)=>({type,props,children});
  const bindings={n:()=>({createElement:h}),t:"button",ReviewEvidence:null,ProjectReading:null,PaperShelf:null,
    Attachments:null,decodeBase64Bytes:null,downloadClick:(e,name,blob)=>{downloaded={name,blob}},default:null};
  const mod=new vm.SourceTextModule(fs.readFileSync("frontend/ui/public-literature.js","utf8"));
  await mod.link(()=>new vm.SyntheticModule(Object.keys(bindings),function(){for(const [k,v] of Object.entries(bindings)) this.setExport(k,v)}));
  await mod.evaluate();
  let shellDownload,blob;
  const shell=new vm.SourceTextModule(fs.readFileSync("frontend/open_shell/workspaces/manuscript-workspace.js","utf8"));
  const shellBindings={n:bindings.n,t:"button",ErrorBoundary:null,AcademicClosuresCard:null,
    BookSvg:null,CitationSealSvg:null,SearchLensSvg:null,TargetSvg:null,CodeSvg:null,ChartSvg:null,
    EditPenSvg:null,DownloadSvg:null,SaveSvg:null,GlobeSvg:null,SendPromptSvg:null,CloseXSvg:null,
    DonutScoreRing:null,ProjectPathPickerField:null,WorkspaceHeader:null,AccessibleTabs:null,
    StructuredStudyDesignForm:null,LiteratureShelfAndReadingPanel:null,BibtexAndDraftCompilerPanel:null,FigureArchiveGallery:null};
  await shell.link(()=>new vm.SyntheticModule(Object.keys(shellBindings),function(){for(const [k,v] of Object.entries(shellBindings)) this.setExport(k,v)}));
  await shell.evaluate();
  global.document={createElement:()=>({click(){shellDownload=this.download}})};
  URL.createObjectURL=b=>{blob=b;return "blob:test"};
  global.setTimeout=()=>{};
  const labels={"complete":"已完成本次查询范围","partial":"部分覆盖","failed":"全部来源失败","unknown":"覆盖未知"};
  for(const current of JSON.parse(fs.readFileSync(0,"utf8"))){
    const tree=mod.namespace.Sources({current});
    assert.ok(tree.children.some(n=>n.children.includes("检索覆盖 · "+labels[current.coverage.status])));
    const history=tree.children.find(n=>typeof n.type==="function");
    const content=JSON.stringify(history.type(history.props));
    for(const s of current.sources){
      if(s.status===503) assert.ok(content.includes("重试 "+s.service));
      if(s.missingDoi) assert.ok(content.includes("缺少有效 DOI 1 条"));
      if(s.reportedTotal===12) assert.ok(content.includes("已取回 1 / 12 条"));
    }
    tree.children.find(n=>n.children.includes("导出检索记录")).props.onClick({});
    assert.equal(downloaded.name,"search-"+current.id+".json");
    assert.deepEqual(JSON.parse(await downloaded.blob.text()),current);
    const receipt={coverage:current.coverage,items:current.works};
    shell.namespace.exportSearchReceipt(receipt);
    assert.equal(shellDownload,"search-"+current.id+".json");
    assert.deepEqual(JSON.parse(await blob.text()),receipt);
  }
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        subprocess.run(["node","--experimental-vm-modules","-e",js],input=json.dumps(cases).encode(),check=True)

    def test_single_doi_verification_keeps_topic_hit_sources_intact(self):
        verified=catalog.record("OpenAlex","W-test",DOI,"Research",[],2015,"")
        with patch.object(catalog,"exact",return_value=({"status":200},[verified])):
            self.include()
        work=self.lib.public_results(*self.scope,self.query)["current"]["works"][0]
        self.assertEqual(["Crossref"],[source["source"] for source in work["origins"]])
        self.assertEqual("W-test",work["verifiedRecord"])

    def test_corrupt_source_and_foreign_work_refused(self):
        with self.assertRaises(KeyError):self.lib.public_screen(*self.other,self.query,DOI,True,"test")
        self.include();hit=self.hits()[0];n=self.add(hit,self.paragraph)
        with self.lib.selected(self.scope[0]) as (p,lease,j),p.transaction(write=True) as db:
            db.execute("UPDATE lit_editions SET xml=?",(b"changed",))
        with self.assertRaises(ValueError):self.lib.public_reopen(*self.scope,n["id"])
        with self.assertRaises(ValueError):self.lib.public_supplement(*self.scope,self.query,DOI,"foreign")
    def test_no_physical_page_cannot_be_promoted_even_with_the_correct_xml_anchor(self):
        self.include()
        hit=self.lib.public_passages(*self.scope,self.query,DOI,"causal relationship")["hits"][0]
        self.assertIsNone(hit["page"])
        with self.assertRaises(ValueError):
            self.add(hit,hit["text"])
        self.assertEqual([],self.lib.public_results(*self.scope,self.query)["notes"])

    def test_singleton_cannot_replace_publisher_identity(self):
        with patch.object(desk,"engine",return_value={"pages":["other publication"]}):
            with self.assertRaises(ValueError):self.include()
        self.assertEqual("待筛选",self.lib.public_results(*self.scope,self.query)["current"]["works"][0]["status"])
    def test_reading_an_old_project_does_not_change_its_schema(self):
        fresh=self.lib.create("旧项目")["id"];chat=self.lib.new_chat(fresh)["id"]
        self.assertEqual([],self.lib.public_results(fresh,chat,None)["notes"])
        with self.lib.selected(fresh) as (p,l,j),p.transaction() as db:
            self.assertEqual(0,db.execute("SELECT count(*) FROM sqlite_master WHERE name='lit_queries'").fetchone()[0])

class Records(TestCase):
    def test_catalogue_preserves_error_and_unifies_source_ids(self):
        raw=json.dumps({"message":{"items":[{"DOI":DOI,"title":["X"],"published":{"date-parts":[[2014]]},"author":[{"given":"A","family":"B"}]}]}}).encode()
        with patch.object(catalog,"fetch",side_effect=[({"status":200},raw),({"status":429},b'{"error":"budget"}')]):
            responses,rows=catalog.search("query","plos")
        self.assertEqual(2,len(responses));self.assertEqual(429,responses[1]["status"])
        self.assertEqual(["A B"],rows[0]["authors"])
        self.assertEqual(2014,rows[0]["year"])
    def test_full_sentences_and_supplement_membership(self):
        from local_public_library import verdict
        sentence="This observational study identified an association."
        text=sentence+" This design cannot establish causality."
        self.assertEqual("原文支持",verdict(sentence,text))
        self.assertEqual("证据不足",verdict("identified an association",text))
        supp=b'<supplementary-material xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="info:doi/10.1371/journal.pone.12345.s001"><label>S1</label></supplementary-material>'
        xml=XML.replace(b"</sec>",supp+b"</sec>")
        self.assertEqual("S1",src.parse_article(xml,DOI)["supplements"][0]["label"])
        self.assertEqual([],src.parse_article(xml.replace(b".12345.s001",b".99999.s001"),DOI)["supplements"])

    def test_validate_source_roots_and_pages(self):
        with self.assertRaises(ValueError):src.parse_article(XML.replace(b"Creative Commons Attribution",b"Closed"),DOI)
        with self.assertRaises(ValueError):src.parse_article(b'<!ENTITY x "a">',DOI)
        with self.assertRaises(ValueError):src.publisher_url("10.1/unknown","printable")
        self.assertEqual([],src.parse_article(XML,DOI)["supplements"])
        with patch.object(catalog,"fetch",return_value=({"status":403},b"forbidden")):
            with self.assertRaises(ValueError):src.download(DOI,"printable",300)
    def test_anonymous_topic_limit_does_not_repeat_a_request_inside_retry_window(self):
        from datetime import datetime,timezone,timedelta
        now=datetime.now(timezone.utc)
        limited={"service":"OpenAlex","status":429,"retryAfter":"600","date":now.isoformat(),"raw":"original"}
        backoff=catalog.retry_window([limited],now)
        self.assertTrue(backoff["deferred"])
        self.assertNotIn("raw",backoff)
        self.assertIsNone(catalog.retry_window([limited],now+timedelta(minutes=12)))
        with patch.object(catalog,"lookup",return_value=({"status":200},[])) as find:
            saved,_=catalog.search("next","all",backoff)
            find.assert_called_once()
            self.assertIn("deferredUrl",saved[1])

    def test_missing_inputs_and_page_are_refused(self):
        from local_public_library import text_field
        for v in (" ",None,3,"abcdef"):
            with self.assertRaises(ValueError):text_field(v,4)
        for n in (True,0,2):
            with self.assertRaises(ValueError):desk.passage({"paragraphs":"[{}]"},n)
