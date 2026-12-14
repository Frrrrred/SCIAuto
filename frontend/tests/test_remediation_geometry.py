"""Real attachment geometry and cross-viewer regression anchors for W04."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FIXTURE_ROOT as _FIXTURE_ROOT, FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
from pathlib import Path
import math
import struct
import tempfile
import unittest

import local_science_studio as studio
from workbench.plot_data import DataError

SAMPLES=_FIXTURE_ROOT/"reports/v5/workstation"
VTK=b"# vtk DataFile Version 3.0\nunit triangle\nASCII\nDATASET POLYDATA\nPOINTS 3 float\n0 0 0 1 0 0 0 1 0\nPOLYGONS 1 4\n3 0 1 2\n"
NINE=[(11,4,-1),(21,12,9),(8,11,3),(24,5,5),(17,0,7),(15,16,1),(12,10,-4),(20,6,12),(10,13,7)]


def inspect(raw,name):
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder)/name).write_bytes(raw)
        return studio.inspect_workspace_file(folder,name)


class TestGeometry(unittest.TestCase):
    def test_polydata_records_and_tail(self):
        for tail in (b"",b"\n\r\n \n"):
            d=inspect(VTK+tail,"triangle.vtk")
            self.assertEqual((d["triangleCount"],d["surfaceArea"]),(1,0.5))
            self.assertEqual(d["triangles"],[[[0,0,0],[1,0,0],[0,1,0]]])

    def test_nine_original_binary_points(self):
        d=inspect((SAMPLES/"point-clouds/samples/九色深度对照.ply").read_bytes(),"nine.ply")
        self.assertEqual(d["vertexCount"],9)
        self.assertEqual([tuple(p[:3]) for p in d["points"]],NINE)
        self.assertEqual(d["points"][0][3:],[13,4,100])
        self.assertEqual(d["points"][-1][3:],[17,200,125])

    def test_ply_faces_and_stl_mesh(self):
        for name,count in (("偏心棱锥.ply",6),("不等边四面体.stl",4)):
            d=inspect((SAMPLES/"meshes/samples"/name).read_bytes(),name)
            self.assertEqual((d["category"],len(d["triangles"]),d["triangleCount"]),("mesh",count,count))

    def test_bad_geometries_have_no_successful_placeholder(self):
        for raw,name in ((VTK.replace(b"3 0 1 2",b"3 0 1 8"),"broken.vtk"),
                         ((SAMPLES/"point-clouds/samples/九色深度对照.ply").read_bytes()[:-2],"short.ply")):
            with self.assertRaises((DataError,ValueError)):
                inspect(raw,name)

    def test_vtk_binary_grid_and_obj_coordinates(self):
        binary=VTK.split(b"POINTS")[0].replace(b"ASCII",b"BINARY")+b"POINTS 3 float\n"+struct.pack(">9f",0,0,0,1,0,0,0,1,0)+b"\nPOLYGONS 1 4\n"+struct.pack(">4i",3,0,1,2)+b"\n"
        self.assertEqual(inspect(binary,"triangle.vtk")["surfaceArea"],0.5)
        tetra=SAMPLES.parent/"agent/resource-catalogue/local-evidence/round3/samples/one-tetra.vtk"
        d=inspect(tetra.read_bytes(),"solid.vtk")
        self.assertEqual(d["triangleCount"],4)
        self.assertAlmostEqual(d["surfaceArea"],13+math.sqrt(61))
        concave=b"v 0 0 0\nv 3 0 0\nv 3 3 0\nv 2 1 0\nv 0 3 0\nf -5 -4 -3 -2 -1\n"
        d=inspect(concave,"concave.obj")
        self.assertEqual((d["triangleCount"],d["surfaceArea"]),(3,6))

    def test_molecular_order_and_xyz_empty_comment(self):
        d=inspect((SAMPLES/"molecules/samples/二氧化碳.mol").read_bytes(),"co2.mol")
        self.assertEqual((d["atomCount"],d["bondOrders"],d["bondSource"]),(3,[2,2],"file"))
        x=inspect(b"2\n\nH 0 0 0\nH 0 0 0.74\n","hydrogen.xyz")
        self.assertEqual((x["atomCount"],x["bondSource"]),(2,"distance"))

    def test_tree_identity_lengths_and_complete_input(self):
        d=inspect((SAMPLES/"phylogeny/samples/五叶树.nwk").read_bytes(),"tree.nwk")
        self.assertEqual(d["root"]["name"],"Root")
        pair=d["root"]["children"][0]
        self.assertEqual((pair["name"],pair["children"][1]["name"],pair["children"][1]["length"]),("Pair","Blue Lake",1.5))
        self.assertIsNone(inspect(b"(A,B:0);","ok.nwk")["root"]["children"][0]["length"])
        for bad in (b"(A:bad,B);",b"(A,B;",b"(A,B);trailing"):
            with self.assertRaises(ValueError):inspect(bad,"bad.nwk")

    def test_alignment_extend_and_validate(self):
        d=inspect((SAMPLES/"alignments/samples/滚动边界.AFA").read_bytes(),"long.afa")
        self.assertEqual(d["sequences"][139]["sequence"][597:600],"STV")
        with self.assertRaises(ValueError):inspect(b"some unrelated text\n","bad.aln")

    def test_office_data_identity(self):
        x=inspect((SAMPLES/"office/samples/readings.xlsx").read_bytes(),"sheets.xlsx")
        east=next(i for i in x["sheets"] if i["name"]=="East")
        text={i["ref"]:i for i in east["cells"]}
        self.assertEqual(text["A1"]["value"],"SHEET-EAST-41")
        self.assertEqual(text["A4"]["formula"],"445+7")
        for ext in ("pptx","docx"):
            with self.assertRaises(ValueError):inspect(b"broken","bad."+ext)

    def test_vtk_offsets_and_degenerate_strip_connectors(self):
        old=VTK[VTK.index(b"POLYGONS"):]
        new=b"POLYGONS 2 3\nOFFSETS vtktypeint64\n0 3\nCONNECTIVITY vtktypeint64\n0 1 2\n"
        d=inspect(VTK.replace(b"3.0",b"5.1").replace(old,new),"new.vtk")
        self.assertEqual((d["triangleCount"],d["surfaceArea"]),(1,0.5))
        strip=VTK.split(b"POINTS")[0]+b"POINTS 6 float\n0 0 0 1 0 0 0 1 0 3 0 0 4 0 0 3 1 0\nTRIANGLE_STRIPS 1 9\n8 0 1 2 2 3 3 4 5\n"
        d=inspect(strip,"strip.vtk")
        self.assertEqual((d["triangleCount"],d["surfaceArea"]),(2,1))

    def test_missing_pcd_points_preserve_source_ids(self):
        pcd=b"VERSION .7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nWIDTH 2\nHEIGHT 2\nPOINTS 4\nDATA ascii\n1 2 3\nnan nan nan\n4 5 6\n7 8 9\n"
        d=inspect(pcd,"scan.pcd")
        self.assertEqual((d["vertexCount"],d["invalidPointCount"],d["pointIds"]),(4,1,[0,2,3]))

    def test_ooxml_uses_relationship_order_and_xml_entities(self):
        import io
        import zipfile
        import xml.etree.ElementTree as ET
        from workbench.ooxml_parts import ordered_parts
        for file,main,element,folder in (("readings.xlsx","xl/workbook.xml","sheet","xl/worksheets"),
                                         ("briefing.pptx","ppt/presentation.xml","sldId","ppt/slides")):
            source=SAMPLES/"office/samples"/file
            output=io.BytesIO()
            with zipfile.ZipFile(source) as before,zipfile.ZipFile(output,"w") as after:
                parts=ordered_parts(before,main,element,folder)
                order=ET.fromstring(before.read(main))
                parent=next(p for p in order.iter() if len(p) and p[0].tag.rsplit("}",1)[-1]==element)
                parent[:]=list(reversed(parent[:]))
                for key in before.namelist():
                    after.writestr(key,ET.tostring(order) if key==main else before.read(key))
            result=inspect(output.getvalue(),file)
            if file.endswith("xlsx"):
                self.assertEqual([s["name"] for s in result["sheets"]],["West","East","North"])
                self.assertEqual(result["sheets"][0]["cells"][0]["value"],"SHEET-WEST-79")
            else:
                self.assertEqual([s["part"] for s in result["slides"]],[part for _,part in reversed(parts)])
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w") as z:z.writestr("word/document.xml",'<w:document xmlns:w="urn:w"><w:p><w:r><w:t>A &amp; </w:t><w:t>B</w:t></w:r></w:p></w:document>')
        self.assertEqual(inspect(b.getvalue(),"text.docx")["paragraphs"],["A & B"])

    def test_drawio_compressed_page_identity_and_attachment_digest(self):
        import base64
        import zlib
        from urllib.parse import quote
        xml='<mxGraphModel><root><mxCell id="a" value="A" vertex="1"/><mxCell id="b" value="B" vertex="1"/><mxCell edge="1" source="a" target="b"/></root></mxGraphModel>'
        pack=zlib.compressobj(wbits=-15)
        payload=base64.b64encode(pack.compress(quote(xml).encode())+pack.flush())
        d=inspect(b'<mxfile><diagram name="Test">'+payload+b'</diagram></mxfile>',"a.drawio")
        self.assertEqual(d["labels"],["A","B"])
        self.assertEqual(d["pages"][0]["edges"],[{"source":"a","target":"b","label":""}])
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/"data.vtk").write_bytes(VTK)
            with self.assertRaisesRegex(DataError,"版本"):
                studio.inspect_workspace_file(folder,"data.vtk",expected_sha="0"*64)
