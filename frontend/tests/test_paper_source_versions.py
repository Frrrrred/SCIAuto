import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from workbench import agent_tools,paper2agent_factory as factory,paper_outputs

class PaperVersions(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.ctx=agent_tools.ToolContext(project_path=self.root,chat_id="",job_id="paper")
    def test_full_and_selected_pages_bind_the_actual_pdf(self):
        import fitz
        products=[]
        for value in (17,34):
            p=self.root/("paper"+str(value)+".pdf")
            with fitz.open() as pdf:
                for n in range(1,14):
                    page=pdf.new_page()
                    if n!=5:page.insert_text((40,60),f"Final result: amplitude = {value}; "+("no improvement" if value==17 else "improved") if n==13 else "Shared introduction")
                pdf.save(p)
            row=factory.run_paper2agent(self.ctx,dict(name="study",workflow="paper-to-skill",paper_path=p.name))
            body=(self.root/row["skillPath"]).read_text("utf8")
            self.assertIn("p.13",body);self.assertIn("no improvement" if value==17 else "improved",body)
            self.assertEqual([5],row["paperSource"]["emptyPages"])
            selected=factory.run_paper2agent(self.ctx,dict(name="selection",workflow="paper-to-skill",paper_path=p.name,paper_pages=[13]))
            self.assertEqual("selected",selected["paperSource"]["coverage"])
            products.append(row)
        self.assertNotEqual(products[0]["skillPath"],products[1]["skillPath"])
        self.assertNotEqual(products[0]["paperSource"]["sha256"],products[1]["paperSource"]["sha256"])
    def test_soft_wrapped_negative_text_is_not_a_candidate(self):
        for line in ("We used filtration in the pilot, but not in the formal workflow.",
                     "We used filtration in the pilot,\nbut not in the formal workflow."):
            p=self.root/"study.md";p.write_text("## Methods\n"+line+"\nWe calibrated the detector.\n","utf8")
            item,source=paper_outputs.grounded_args(self.ctx,{"source_path":p.name},"patent")
            self.assertEqual(1,len(item["claims"]))
            self.assertIn("calibrated",item["claims"][0]);self.assertNotIn("filtration",str(item["embodiments"]))
            self.assertIn("not in the formal",str(item["source_map"]))

    def test_long_paper_is_readable_after_mount_and_bound_to_evidence(self):
        from local_backend import Library
        import local_members, os
        lib=Library(self.root/"library",[])
        project=lib.create("paper");key=project["id"];root=Path(project["workdir"])
        source=root/"study.md"
        source.write_text("# Title"+chr(10)+("Methods: measured amplitude = 8."+chr(10))*4200+"Final result: no improvement.","utf8")
        args=dict(name="long-paper",workflow="paper-to-skill",paper_path=source.name)
        result=lib.lab_resources(key,"paper2agent",args)
        self.assertTrue(result.get("ok"),result)
        offer=result["mountOffer"];refs=result["skillReferences"]
        self.assertGreater(len(refs),1)
        self.assertTrue(lib.lab_resources(key,"paper2agent-mount",offer)["ok"])
        package=root/".agents/skills/long-paper"
        def read_member(path):
            with path.open("rb") as stream:
                return local_members.read_text(stream.fileno(),os.fstat(stream.fileno()))
        self.assertIn(refs[-1],str(read_member(package/"SKILL.md")))
        text="".join(str(read_member(package/name)) for name in refs)
        self.assertIn("Final result: no improvement.",text)
        source.write_text("different version","utf8")
        with self.assertRaises(ValueError): lib.lab_resources(key,"paper2agent-mount",offer)

    def test_long_qualifiers_are_kept_across_display_and_pdf_lines(self):
        import fitz
        long="We calibrated the detector using "+("the reference sensor and " * 18)+"only for instruments above 50 Hz."
        p=self.root/"study.md";p.write_text("## Methods"+chr(10)+long,"utf8")
        item,_=paper_outputs.grounded_args(self.ctx,{"source_path":p.name},"patent")
        self.assertEqual(1,len(item["embodiments"])); self.assertIn("only for instruments above 50 Hz",item["claims"][0])
        for ext in ("md","pdf"):
            words=["We used filtration in the pilot, i.e.","not in the formal workflow.","We calibrated the detector."]
            p=self.root/("pilot."+ext)
            if ext=="md": p.write_text(chr(10).join(["## Methods",*words]),"utf8")
            else:
                with fitz.open() as doc:
                    page=doc.new_page()
                    for i,line in enumerate(["Methods",*words]):page.insert_text((40,50+i*20),line)
                    doc.save(p)
            item,_=paper_outputs.grounded_args(self.ctx,{"source_path":p.name},"patent")
            self.assertEqual(1,len(item["embodiments"]),item)
            self.assertIn("calibrated",item["claims"][0]);self.assertNotIn("filtration",str(item["embodiments"]))
