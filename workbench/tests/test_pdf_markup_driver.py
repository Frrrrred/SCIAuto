from base64 import b64encode,b64decode
from io import BytesIO
import unittest
from pypdf import PdfWriter,PdfReader
from pypdf.generic import RectangleObject
from workbench.pdf_markup_driver import annotated,page_point

class PDFMarks(unittest.TestCase):
    def test_crop_rotations(self):
        bounds=(50,100,250,200)
        for rotation,answer in [(0,(100,180)),(90,(90,125)),(180,(200,120)),(270,(210,175))]:
            self.assertEqual(answer,page_point(bounds,rotation,.25,.2))

    def test_source_copy_and_reimport_have_distinct_ids(self):
        w=PdfWriter();p=w.add_blank_page(width=300,height=200);p.cropbox=RectangleObject((10,20,210,170))
        w.add_metadata({"/Title":"Original report"})
        buf=BytesIO();w.write(buf)
        mark=dict(page=1,color="cyan",boxes=[[.15,.2,.4,.3],[.1,.35,.5,.42]],note="读数一",quote="result")
        data=b64encode(buf.getvalue()).decode()
        one=annotated(dict(pdf=data,marks=[mark]))["pdf"]
        two=annotated(dict(pdf=one,marks=[mark|{"color":"yellow","note":"复核二"}]))["pdf"]
        self.assertNotIn("/Annots",PdfReader(BytesIO(b64decode(data))).pages[0])
        reader=PdfReader(BytesIO(b64decode(two)));self.assertEqual("Original report",reader.metadata.title)
        first,second=[v.get_object() for v in reader.pages[0]["/Annots"]]
        self.assertNotEqual(first["/NM"],second["/NM"])
        self.assertEqual(("读数一","复核二"),(first["/Contents"],second["/Contents"]))
        self.assertEqual([0,1,1],first["/C"]);self.assertEqual("/Highlight",second["/Subtype"])
        self.assertEqual([40,140,90,140,40,125,90,125],first["/QuadPoints"][:8])
        self.assertEqual(16,len(second["/QuadPoints"]))
