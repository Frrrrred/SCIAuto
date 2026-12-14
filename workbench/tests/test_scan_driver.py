import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from workbench import scan_driver as scan

HEADER="level\tleft\ttop\twidth\theight\tconf\ttext\n"
class ScanDriverTests(unittest.TestCase):
    def test_pixels_offsets_and_confidence_boundary(self):
        raw=HEADER+"4\t0\t0\t100\t50\t-1\tignored\n5\t10\t5\t30\t10\t75\tZ1\n5\t50\t20\t20\t10\t92\t37.86\n"
        p=scan.parse(raw,(100,50),2)
        self.assertEqual((2,"Z1 37.86",False),(p["page"],p["text"],p["review"]))
        self.assertEqual({"text":"37.86","start":3,"end":8,"box":[.5,.4,.7,.6],"confidence":92.0},p["words"][1])
        self.assertEqual([.1,.1,.4,.3],p["words"][0]["box"])
        self.assertTrue(scan.parse(raw.replace("\t75\t","\t74.99\t"),(100,50),2)["review"])
        self.assertEqual({"page":3,"text":"","words":[],"review":True},scan.parse(HEADER,(2,2),3))

    def test_rasterizer_uses_physical_page_and_displayed_crop(self):
        with patch.object(scan.subprocess,"run") as run:
            out=scan.render(Path("input.pdf"),4,Path("out"))
        args=run.call_args.args[0]
        self.assertEqual("4",args[args.index("-f")+1]);self.assertEqual("4",args[args.index("-l")+1])
        self.assertIn("-cropbox",args);self.assertEqual(str(scan.MAX_EDGE),args[args.index("-scale-to")+1])
        self.assertEqual(Path("out/page.pgm"),out)

    def test_raster_and_engine_identity(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import sys
        image=Mock();image.open.return_value.__enter__=Mock(return_value=SimpleNamespace(size=(100,40)));image.open.return_value.__exit__=Mock(return_value=False)
        with patch.dict(sys.modules,{"PIL":SimpleNamespace(Image=image)}),patch.object(scan,"render",return_value=Path("page.pgm")),patch.object(scan.subprocess,"run",return_value=SimpleNamespace(stdout=HEADER.encode())) as task:
            rec=scan.recognize("input",2,Path("."))
        self.assertEqual((100,40,2),(rec["width"],rec["height"],rec["page"]))
        self.assertIn("eng+chi_sim",task.call_args.args[0])
        with TemporaryDirectory() as tmp,patch.object(scan,"recognize",return_value={"words":[]}) as reader,patch.object(scan.subprocess,"check_output",return_value="tesseract 5.3.0\nother"):
            root=Path(tmp);args={"data":base64.b64encode(b"original").decode(),"pages":[3,7]}
            result=scan.recognize_all(args,root);self.assertEqual(b"original",(root/"input.pdf").read_bytes())
            self.assertEqual([3,7],[c.args[1] for c in reader.call_args_list]);self.assertEqual("tesseract 5.3.0",result["engine"])
            reader.return_value={"words":[0]*12500}
            self.assertEqual(2,len(scan.recognize_all(args,root)["pages"]))
            reader.return_value={"words":[0]*12501}
            with self.assertRaisesRegex(ValueError,"容量"):scan.recognize_all(args,root)
