from decimal import Decimal
import json
import unittest
from workbench import compaction, file_diff, science_plot,table_formats

class ScientificEvidence(unittest.TestCase):
    def test_compound_units_require_the_same_metric_and_witness(self):
        tool={"callId":"measurement","isError":False,"value":json.dumps({"ok":True,"stdout":"speed=2.5 m/s"})}
        for claim,wanted in [("speed=2.5 m/s",True),("speed=2.5 km/h",False),("speed=2.5 kg",False),("noise=2.5 m/s",False),("speed=2.5",False)]:
            with self.subTest(claim=claim):
                state=compaction.build_scientific_compaction_state([{"role":"assistant","turn":"one","tool":tool,"content":claim}])["state"]
                self.assertIs(wanted,state["keyNumbers"][0]["verified"])

    def test_later_attachment_replaces_active_digest_and_retains_history(self):
        msgs=[dict(turn=t,role="user",content="data",files=[{"name":"values.csv","sha256":sha*64}]) for t,sha in (("one","a"),("two","b"))]
        msgs[-1]["files"]+= [{"name":"observations.npy","sha256":"c"*64}]
        state=compaction.build_scientific_compaction_state(msgs)["state"]
        rows={r["path"]:r for r in state["activeDatasets"]}
        self.assertEqual("b"*64,rows["values.csv"]["sha256"])
        self.assertEqual("a"*64,rows["values.csv"]["history"][0]["sha256"])
        self.assertEqual("c"*64,rows["observations.npy"]["sha256"])

    def test_group_identity_and_means_remain_distinct(self):
        spec=dict(method="mean-sd",x="group",y="value",xUnit="",yUnit="")
        x,y="1.00000000000001","1.00000000000002"
        rows=[(x,"1"),(x,"3"),(y,"4"),(y,"6")]
        stats,svg=science_plot.calculate(rows,spec)
        self.assertEqual([(x,"2"),(y,"5")],[(g["x"],g["mean"]) for g in stats["groups"]])
        self.assertIn(x,svg); self.assertIn(y,svg)

    def test_excel_unit_literal_is_display_only(self):
        self.assertEqual("1.23 mg/L",table_formats.display("1.23456789",'0.00 "mg/L"')["displayedAs"])

    def test_tabular_and_svg_changes_retain_source_precision(self):
        a,b=b"a,b,c,d,e\n0,0,0,0,1.0000001\n",b"a,b,c,d,e\n0,0,0,0,1.0000002\n"
        row=file_diff.semantic_diff("table.csv",a,b)["numericDeltas"]["e"]
        self.assertEqual(Decimal("0.0000001"),Decimal(str(row["deltaMean"])))
        svg=b'<svg><circle cx="2" cy="1" r="2"/></svg>'
        newer=svg.replace(b'cx="2"',b'cx="3"')
        self.assertTrue(file_diff.semantic_diff("fig.svg",svg,newer)["geometryChanged"])
        self.assertFalse(file_diff.semantic_diff("fig.svg",svg,svg)["geometryChanged"])

    def test_large_cancellation_and_svg_parent_transform(self):
        left=b"x\n1e100\n1\n-1e100\n"
        right=b"x\n1e100\n2\n-1e100\n"
        d=file_diff.semantic_diff("results.csv",left,right)["numericDeltas"]["x"]
        self.assertEqual(["1","3"],d["exactDelta"]);self.assertGreater(Decimal(d["deltaMean"]),0)
        a=b'<svg><g transform="translate(10)"><circle/></g></svg>'
        b=b'<svg><g transform="translate(10)"></g><circle/></svg>'
        self.assertTrue(file_diff.semantic_diff("plot.svg",a,b)["geometryChanged"])

    def test_unknown_or_partial_units_remain_uncertified(self):
        for claim,raw in [
            ("2.5 m","2.5 m s⁻¹"), ("2.5 m/s","2.5 m/s⁻¹"), ("2.5","2.5 毫米/秒"),
            ("2.5 mph","2.5 knots"), ("2.5 m/s","2.5 m/s²"), ("2.5 m/s","2.5 m/s×kg"),
            ("2.5 m/s","2.5 m/s2"), ("2.5 m/s","2.5 m/S"), ("2.5 m/h","2.5 m/H"),
        ]:
            tool=dict(callId="measurement",isError=False,value=json.dumps(dict(ok=True,stdout="speed="+raw)))
            msgs=[dict(role="assistant",turn="a",tool=tool,content="speed="+claim)]
            self.assertFalse(compaction.build_scientific_compaction_state(msgs)["state"]["keyNumbers"][0]["verified"])

    def test_precise_groups_reopen_replay_and_figure_export(self):
        import base64, hashlib, io, zipfile
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from local_backend import Library
        with TemporaryDirectory() as folder:
            lib=Library(Path(folder),[]);proj=lib.create("precision");key=proj["id"];chat=lib.new_chat(key)["id"]
            x,y="1.00000000000001","1.00000000000002";pairs=[[x,"1"],[x,"3"],[y,"4"],[y,"6"]]
            raw=("x,y"+chr(10)+chr(10).join(",".join(r) for r in pairs)+chr(10)).encode()
            path=Path(proj["workdir"])/"study.csv";path.write_bytes(raw)
            item=next(i for i in lib.members(key,"")["items"] if i["name"]==path.name)
            result=lib.data_figure(key,chat,item,hashlib.sha256(raw).hexdigest(),"a"*32,dict(x="x",y="y",xUnit="",yUnit="",method="mean-sd"))
            lib=Library(Path(folder),[]);image=result["id"];head=lib.vector_image(key,image)
            restored=lib.conversation(key,chat)["dataFigures"][0]
            for stats in (restored["stats"],lib.replay_figure(key,chat,image)["stats"]):
                self.assertEqual([(x,"2"),(y,"5")],[(g["x"],g["mean"]) for g in stats["groups"]])
            package=lib.figure_package(key,chat,image,head["version"])
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(package["base64"]))) as z:
                self.assertEqual(raw,z.read("original.csv"));self.assertEqual(head["svg"].encode(),z.read("figure.svg"))
                self.assertEqual(pairs,json.loads(z.read("input.json"))["data"]["pairs"])
            self.assertEqual(raw,path.read_bytes())

    def test_excel_field_eligibility_uses_cell_type_with_displayed_units(self):
        from io import BytesIO
        from zipfile import ZipFile
        from openpyxl import Workbook
        from workbench import figure_tables,table_precision
        book=Workbook();sheet=book.active
        sheet.append(["plain","unit","percent","day","literal","uncached","cached"])
        sheet.append([1.23456789,1.23456789,.25,45000,"text","=1+2","=1+2"])
        for cell,fmt in (("A2","0.00"),("B2",'0.00 "mg/L"'),("C2","0%"),("D2","yyyy-mm-dd")):
            sheet[cell].number_format=fmt
        raw=BytesIO();book.save(raw);book.close()
        modified=BytesIO()
        from xml.etree import ElementTree as ET
        with ZipFile(raw) as src,ZipFile(modified,"w") as target:
            for name in src.namelist():
                data=src.read(name)
                if name=="xl/worksheets/sheet1.xml":
                    node=ET.fromstring(data);node.find(".//{*}c[@r='G2']/{*}v").text="3";data=ET.tostring(node)
                target.writestr(name,data)
        data=modified.getvalue()
        fields=figure_tables.read(data,"format.xlsx",["plain","unit"])
        self.assertEqual([["1.23456789","1.23456789"]],fields["pairs"])
        meta={c["name"]:c for c in fields["fields"]}
        self.assertEqual({"plain","unit","percent","cached"},{k for k,c in meta.items() if c["numeric"]})
        for name in ("day","literal","uncached"):self.assertTrue(meta[name]["numericReason"])
