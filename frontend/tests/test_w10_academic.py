"""Academic outputs must reflect the selected paper and the current authority response."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import academic_deliverables as academic, agent_tools, science_precision

ROOT=_REPO_PATH
ARCHIVE=ROOT/'reports/v4/literature/sources/search-1-Crossref.json'


def bibliography(m):
    authors=' and '.join(a['family']+', '+a.get('given','') for a in m['author'])
    fields=dict(title=m['title'][0], doi=m['DOI'], journal=m['container-title'][0], author=authors,
                volume=m['volume'], number=m['issue'], pages=m['page'], year=str(m['published']['date-parts'][0][0]))
    return '@article{record,'+',\n'.join(k+'={'+v+'}' for k,v in fields.items())+'}'


class AcademicPaths(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx=agent_tools.ToolContext(project_path=self.root,chat_id='',job_id='1234')
        if ARCHIVE.is_file():
            self.message=json.loads(ARCHIVE.read_bytes())['message']['items'][0]
        else:
            self.message={
                'DOI': '10.1038/s41586-021-03819-2',
                'type': 'journal-article',
                'title': ['Highly accurate protein structure prediction with AlphaFold'],
                'container-title': ['Nature'],
                'author': [{'family': 'Jumper', 'given': 'John'}, {'family': 'Hassabis', 'given': 'Demis'}],
                'volume': '596',
                'issue': '7787',
                'page': '583-589',
                'published': {'date-parts': [[2021, 7, 15]]},
            }

    def audit(self,text,metadata):
        with patch.object(agent_tools,'_http_get_json',return_value={'message':metadata}):
            return academic._tool_verify_references(self.ctx,{'bibtex':text})

    def test_all_submitted_identifiers_and_record_type(self):
        from workbench import citation_audit
        m = {**self.message,"article-number":"e20"}
        bib = bibliography(m)
        for extra, expected in [(",eid={e20}",1),(",eid={e99}",0),(",issue={wrong}",0)]:
            self.assertEqual(self.audit(bib[:-1]+extra+"}",m)["verifiedCount"],expected)
        electronic = {**self.message, "page":"e0230416"}
        for eid,expected in [("e0230416",1),("e0230417",0)]:
            bib = bibliography(electronic).replace("pages={e0230416}","eid={"+eid+"}")
            self.assertEqual(self.audit(bib,electronic)["verifiedCount"],expected)
        for kind in ("book","dataset"):
            row = {"key":"r","doi":"10.0000/test","title":"Example","author":"A","year":"2020"}
            authority = {"type":kind,"DOI":row["doi"],"title":["Example"],"author":[{"name":"A"}],"issued":{"date-parts":[[2020]]}}
            result=citation_audit.verify(row,lambda _:{"message":authority})
            self.assertEqual(result["status"],"verified")

    def test_quotes_and_negative_method_are_preserved(self):
        from workbench import paper_outputs
        quoted = '"It is worth noting that we did not improve by −1.250 mm." [8]'
        block = "> It is worth noting that the marker did not change."
        out=academic._tool_humanize_prose(self.ctx,{"text":quoted+"\n"+block+"\nIt is worth noting that the control may change."})
        self.assertEqual(out["revisedText"],quoted+"\n"+block+"\nthe control may change.")
        paper=self.root/"exclusions.md"
        paper.write_text("# Test\n## Methods\n本研究未采用离心法。\nWe calibrated the sensor.\n","utf8")
        prepared,_=paper_outputs.grounded_args(self.ctx,{"source_path":paper.name},"patent")
        self.assertEqual(len(prepared["claims"]),1)
        self.assertIn("calibrated",prepared["claims"][0])
        self.assertNotIn("未采用",prepared["claims"][0])
        paper.write_text("# Test\n## Methods\n本研究未采用离心法。\nWe cannot confirm whether we used centrifugation.\nIn an earlier study, the sample was measured by Smith.\n","utf8")
        prepared,_=paper_outputs.grounded_args(self.ctx,{"source_path":paper.name},"patent")
        self.assertEqual(prepared["claims"],[])
        self.assertIn("未采用",str(prepared["source_map"]))
        out=academic._tool_export_patent(self.ctx,{"source_path":paper.name})
        self.assertEqual(out["claimCount"],0)
        paper.write_text("# Test\n## 方法\n我们拟合了线性模型。\n","utf8")
        prepared,_=paper_outputs.grounded_args(self.ctx,{"source_path":paper.name},"patent")
        self.assertIn("拟合了线性模型",prepared["claims"][0])

    def test_drawio_blank_native_outputs_fall_back_to_current_nodes(self):
        import pymupdf
        from types import SimpleNamespace
        def blank(cmd, **kwargs):
            path=Path(cmd[cmd.index("--output")+1])
            if path.suffix==".svg":
                path.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect width="100" height="100"/>'+svg_label+'</svg>')
            else:
                with pymupdf.open() as pdf:
                    pdf.new_page();pdf.save(path)
            return SimpleNamespace(returncode=0,stderr=b"")
        with patch.object(science_precision,"_locate_drawio_exe",return_value="fixture"),patch("subprocess.run",side_effect=blank):
            for svg_label, expected in [("","SVG"),("<text>Signal A</text>","PDF")]:
                out=science_precision._tool_drawio_diagram(self.ctx,{"path":"sample.drawio","nodes":[{"id":"a","label":"Signal A"}]})
                self.assertNotEqual(out["renderer"],"draw.io.exe")
                self.assertIn(expected,out["exportWarning"])
                self.assertIn("Signal A",(self.root/out["svgPath"]).read_text("utf8"))

    def test_selected_paper_digest_survives_listing_refresh(self):
        from local_backend import Library
        lib=Library(self.root/"library",[])
        key=lib.create("Materials")["id"]
        paper=Path(lib.project_path(key))/"study.md"
        paper.write_text("# Test\n## Results\nOutcome A.\n","utf8")
        def item():
            return next(row for row in lib.members(key,"")["items"] if row["name"]==paper.name)
        bound=lib.lab_resources(key,"export-deliverable",{"kind":"bind-source","item":item()})
        self.assertEqual(bound["sha256"],hashlib.sha256(paper.read_bytes()).hexdigest())
        paper.write_text("# Test\n## Results\nOutcome B.\n","utf8")
        for kind in ("pptx","patent","preview"):
            result=lib.lab_resources(key,"export-deliverable",{"kind":kind,"item":item(),"expected_sha":bound["sha256"]})
            self.assertFalse(result["ok"])
            self.assertIn("改变",result["error"])
        self.assertFalse((paper.parent/"releases").exists())

    def test_complete_missing_conflict_and_current_response(self):
        m=self.message
        bib=bibliography(m)
        first=self.audit(bib,m)
        self.assertEqual(first['verifiedCount'],1)
        fields=first['results'][0]['fields']
        self.assertEqual(set(fields),{'doi','title','authors','year','journal','volume','issue','locator'})
        self.assertTrue(all(f['status']=='match' for f in fields.values()))
        for k,new,field in [('DOI','10.5555/other','doi'),('title',['A longer '+m['title'][0]],'title'),
                            ('author',list(reversed(m['author'])),'authors'),('issue',None,'issue')]:
            changed=dict(m)
            if new is None: changed.pop(k)
            else: changed[k]=new
            row=self.audit(bib,changed)['results'][0]
            self.assertNotEqual(row['status'],'verified')
            self.assertNotEqual(row['fields'][field]['status'],'match')
        mixed=bib+'\n'+bib.replace('@article{record','@article(other')[:-1]+')'
        self.assertEqual(self.audit(mixed,m)['total'],2)

    def test_all_required_fields_and_offline_provider_failure(self):
        from workbench.citation_audit import complete
        m=self.message
        bib=bibliography(m)
        for field,name in [('published','year'),('container-title','journal'),('volume','volume'),('page','locator')]:
            changed=dict(m)
            for k in (('published','published-online','published-print','issued') if field=='published' else (field,)):
                changed.pop(k,None)
            report=self.audit(bib,changed)
            self.assertEqual(report['results'][0]['fields'][name]['status'],'missing')
            self.assertFalse(complete(report))
        with patch.object(agent_tools,'_http_get_json',side_effect=OSError("offline fixture")):
            report=academic._tool_verify_references(self.ctx,{'bibtex':bib})
        self.assertEqual(report['verifiedCount'],0)
        self.assertEqual(len(report['results'][0]['receipts']),2)
        self.assertFalse(complete({'total':1,'verifiedCount':1,'ok':True,'flaggedKeys':[]}))
        self.assertTrue(complete(self.audit(bib,m)))

    def test_pdf_middle_result_last_page_source_conflicts_and_image_only(self):
        import pymupdf
        from pptx import Presentation
        p=self.root/'long.pdf'
        with pymupdf.open() as doc:
            for i in range(15):
                page=doc.new_page()
                page.insert_text((40,60),'Control did not change (-0.0325 mm).' if i==8 else f'Observation page {i+1}.')
            doc.save(p)
        r=academic._tool_export_ppt(self.ctx,{'source_path':'long.pdf'})
        text='\n'.join(s.text for sl in Presentation(self.root/r['pptxPath']).slides for s in sl.shapes if s.has_text_frame)
        self.assertIn('p.9',text);self.assertIn('-0.0325 mm',text);self.assertIn('Observation page 15',text)
        with self.assertRaisesRegex(ValueError,'改变'):
            academic._tool_export_ppt(self.ctx,{'source_path':'long.pdf','expected_sha':'0'*64})
        with pymupdf.open() as doc:
            doc.new_page();doc.save(self.root/'blank.pdf')
        with self.assertRaisesRegex(ValueError,'文字'):
            academic._tool_export_ppt(self.ctx,{'source_path':'blank.pdf','output_path':'empty.pptx'})
        self.assertFalse((self.root/'empty.pptx').exists())
        (self.root/'trial.v1.md').write_text('# Trial\nOriginal evidence.','utf8')
        with self.assertRaisesRegex(ValueError,'重名'):
            academic._tool_export_patent(self.ctx,{'source_path':'trial.v1.md','output_path':'trial.v1'})
        self.assertIn('Original evidence.',(self.root/'trial.v1.md').read_text('utf8'))

    def test_bibtex_concatenation_macros_and_literal_code(self):
        m=self.message
        bib=bibliography(m)
        term="title={"+m["title"][0]+"}"
        text=bib.replace(term,term+" # { extension}")
        self.assertEqual(self.audit(text,m)["results"][0]["fields"]["title"]["status"],"mismatch")
        text="@string{papername={"+m["title"][0]+"}}\n"+bib.replace(term,"title=papername")
        self.assertEqual(self.audit(text,m)["verifiedCount"],1)
        self.assertEqual(self.audit(bib.replace(term,"title=unknownmacro"),m)["results"][0]["fields"]["title"]["status"],"unresolved")
        block='~~~python\nprint("It is important to note that x")\n~~~'
        verb=r"\verb|It is worth noting that x|"
        r=academic._tool_humanize_prose(self.ctx,{"text":block+"\n"+verb+"\nIt is worth noting that x may not improve."})
        self.assertEqual(r["revisedText"],block+"\n"+verb+"\nx may not improve.")

    def test_pdf_patent_sections_match_selected_direction(self):
        from docx import Document
        import pymupdf
        with pymupdf.open() as pdf:
            p=pdf.new_page()
            p.insert_text((40,50),"Methods\nWe calibrated the sensor against a reference.\nResults\nNo improvement was observed (-0.375 mm).")
            pdf.save(self.root/"selected.pdf")
        out=academic._tool_export_patent(self.ctx,{'source_path':'selected.pdf'})
        paragraphs=[p.text for p in Document(self.root/out["docxPath"]).paragraphs]
        summary=next(i for i,t in enumerate(paragraphs) if t.startswith("三、发明内容"))
        self.assertIn("No improvement was observed (-0.375 mm).",paragraphs[summary+1])
        self.assertIn("calibrated",paragraphs[-1])
        self.assertEqual(out["claimCount"],1)

    def test_preview_is_bound_and_protected_manuscripts_survive(self):
        from workbench import academic_closures as closures
        path=self.root/"draft.md"
        original=b"    code  block\r\n\r\nvalue  12% [7] [INTERNAL PLAN]\r\n"
        path.write_bytes(original)
        preview=closures.clean_cot_leakage(self.root,path=path.name)
        self.assertEqual(preview["cleanedText"], original.decode().replace("[INTERNAL PLAN]",""))
        path.write_bytes(b"external C")
        with self.assertRaises((ValueError,RuntimeError)):
            closures.clean_cot_leakage(self.root,path=path.name,apply=True,expected=preview["preview"])
        self.assertEqual(path.read_bytes(),b"external C")
        raw=self.root/"raw";raw.mkdir()
        target=raw/"paper.md";target.write_bytes(original)
        for action in (closures.clean_cot_leakage,closures.humanize_bilingual):
            observed=action(self.root,path="raw/paper.md")
            with self.assertRaises(PermissionError):
                action(self.root,path="raw/paper.md",apply=True,expected=observed["preview"])
            self.assertEqual(target.read_bytes(),original)
        path.write_bytes(original)
        observed=closures.clean_cot_leakage(self.root,path=path.name)
        result=closures.clean_cot_leakage(self.root,path=path.name,apply=True,expected=observed["preview"])
        self.assertTrue(result["applied"])
        self.assertEqual(path.read_bytes(),original.replace(b"[INTERNAL PLAN]",b""))

    def test_polish_preserves_direction_exact_quantity_and_layout(self):
        src='值得注意的是，结果在一定程度上似乎表明差异并不显著，Δ = −1.20 mg/L，Δ = −1.20 mg/L [7]。'
        p=self.root/'paper.md'
        p.write_bytes(b'\xef\xbb\xbf'+(src+'\r\ncontrol\n').encode())
        preview=academic._tool_humanize_prose(self.ctx,{'path':'paper.md','mode':'preview'})
        r=academic._tool_humanize_prose(self.ctx,{'path':'paper.md','preview':preview['preview']})
        self.assertTrue(r['preservedTokensVerified'])
        self.assertEqual(p.read_bytes(),b'\xef\xbb\xbf'+(src.removeprefix('值得注意的是，')+'\r\ncontrol\n').encode())

    def test_export_reads_result_at_end_and_keeps_source_identity(self):
        from pptx import Presentation
        from docx import Document
        for suffix,result in [('a','did not improve: -1.25 mm'),('b','improved: +2.75 mm')]:
            src=self.root/(suffix+'.md')
            src.write_text('# Same study\n\n## Methods\nWe recorded lengths.\n\n## Results\nThe treatment '+result+'.','utf8')
            source={'source_path':src.name}
            a=academic._tool_export_ppt(self.ctx,{**source,'output_path':suffix+'.pptx'})
            b=academic._tool_export_patent(self.ctx,{**source,'output_path':'out/'+suffix+'.docx'})
            slides='\n'.join(s.text for sl in Presentation(self.root/a['pptxPath']).slides for s in sl.shapes if s.has_text_frame)
            doc='\n'.join(p.text for p in Document(self.root/b['docxPath']).paragraphs)
            for body in (slides,doc,(self.root/b['disclosureMdPath']).read_text('utf8')):
                self.assertIn(result,body);self.assertIn(hashlib.sha256(src.read_bytes()).hexdigest(),body)
            self.assertEqual(b['claimCount'],1)
            self.assertIn('保护范围待发明人确认',doc)

    def test_lab_runtime_follows_current_executable_and_engine(self):
        import sys
        import local_laboratory
        from types import SimpleNamespace
        # Select the simulated image explicitly. A similarly named image is insufficient.
        self.enterContext(patch("workbench.runtime_paths.locate_science_python", return_value=sys.executable))
        self.enterContext(patch("workbench.runtime_paths._installed_desktop_tool", return_value=None))
        path=self.root/'configured-drawio.exe'
        ok=SimpleNamespace(returncode=0,stdout="r-irkernel:v1")
        off=SimpleNamespace(returncode=1,stdout="")
        with patch.dict("os.environ",{"SCIAUTO_DRAWIO_EXE":str(path),"SCIAUTO_IMAGE_R_KERNEL":"r-irkernel:v1"}),patch("shutil.which",side_effect=lambda n:"offline-docker" if n=="docker" else None),patch("subprocess.run",side_effect=[off,ok,off]):
            a=local_laboratory.operate(None,None,"status",{})
            path.write_bytes(b"fixture marker for availability")
            b=local_laboratory.operate(None,None,"status",{})
            path.unlink()
            c=local_laboratory.operate(None,None,"status",{})
        self.assertEqual([(r["drawioReady"],r["dockerReady"],r["rReady"]) for r in (a,b,c)],
                         [(False,False,False),(True,True,True),(False,False,False)])

    def test_structured_route_and_missing_selection(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from unittest.mock import Mock
        import local_laboratory
        project=SimpleNamespace(path=self.root,check=Mock())
        lib=SimpleNamespace(selected=lambda _:nullcontext((project,None,None)))
        def export(**args): return local_laboratory.operate(lib,"project","export-deliverable",args)
        with self.assertRaisesRegex(ValueError,"选择"):
            export(kind="pptx")
        self.assertFalse((self.root/"releases").exists())
        result=export(kind="pptx",output_path="manual/numbered.pptx",title="Provided by user",slides=[{"title":"Manual","bullets":["Result supplied by user."]}])
        self.assertEqual(result["contentOrigin"],"user-provided")
        self.assertTrue((self.root/result["pptxPath"]).is_file())
        self.assertIsNone(result["source"])

    def test_drawio_failed_cli_cannot_claim_previous_svg(self):
        from types import SimpleNamespace
        (self.root/'fig.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>'+'prior '*30+'</text></svg>','utf8')
        with patch.object(science_precision,'_locate_drawio_exe',return_value='offline-fixture'), patch('subprocess.run',return_value=SimpleNamespace(returncode=1,stderr=b'fixture offline')):
            r=science_precision._tool_drawio_diagram(self.ctx,{'path':'fig.drawio','nodes':[{'id':'x','label':'fresh result'}]})
        self.assertNotEqual(r['renderer'],'draw.io.exe')
        self.assertTrue(r['exportWarning'])
        self.assertIn('fresh result',(self.root/'fig.svg').read_text('utf8'))
