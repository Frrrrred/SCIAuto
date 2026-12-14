"""Precision fixtures share exact decimal observations but format all six signals as 0.06."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FIXTURE_ROOT as _FIXTURE_ROOT, FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
from decimal import Decimal
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from local_science_studio import inspect_workspace_file
from workbench import figure_tables, science_precision, table_formats, table_precision
from workbench.plot_data import DataError

ROOT=_FIXTURE_ROOT
VALUES=[str(Decimal("0.060000123456789")+Decimal(i)*Decimal("0.0000001")) for i in range(6)]


def fixtures():
    source=ROOT/"reports/v5/science/sav-dictionary/instrument.sav"
    data=bytearray(source.read_bytes())
    assert struct.unpack_from("<5i",data,64)==(2,6,0,0,6)
    assert data[232:240].strip()==b"TIME" and data[284:292].strip()==b"SIGNAL"
    assert struct.unpack_from("<ii",data,784)==(999,0)
    assert len(data)==792+48*6 and struct.unpack_from("<I",data,276)[0]==0x50802
    for i,v in enumerate(VALUES):
        struct.pack_into("<dd",data,792+48*i+8,i+1,float(v))
    from openpyxl import Workbook
    book=Workbook();sheet=book.active;sheet.title="Observations";sheet.append(["time","signal"])
    for i,v in enumerate(VALUES,1):
        sheet.append([i,float(v)])
        sheet.cell(i+1,2).number_format="0.00"
    out=io.BytesIO();book.save(out);book.close()
    return {"measure.xlsx":out.getvalue(),"measure.csv":("time,signal\n"+"".join(f"{i},{v}\n" for i,v in enumerate(VALUES,1))).encode(),
            "measure.sav":bytes(data),"damaged.sav":bytes(data[:-1])}


class PrecisionContract(unittest.TestCase):
    def test_six_values_same_display_in_all_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            for name,raw in fixtures().items():
                if name=="damaged.sav":continue
                (Path(folder)/name).write_bytes(raw)
                d=inspect_workspace_file(folder,name,{"display_decimals":2})
                cells={c["ref"]:c for c in d["sheets"][0]["cells"]}
                for i,expected in enumerate(VALUES,2):
                    cell=cells[("C" if name.endswith(".sav") else "B")+str(i)]
                    self.assertEqual(Decimal(cell["rawValue"]),Decimal(expected))
                    self.assertEqual(cell["displayedAs"],"0.06")
                    self.assertTrue(cell["numberFormat"])

    def test_bad_sav_refuses_truncated_data(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/"bad.sav").write_bytes(fixtures()["damaged.sav"])
            with self.assertRaises(DataError):inspect_workspace_file(folder,"bad.sav")

    def test_round_half_away_from_zero_and_format_sections(self):
        for value,fmt,expected in [("2.675","0.00","2.68"),("-2.675","0.00;(0.00)","(2.68)"),
                                   ("0.12675","0.00%","12.68%"),("1234.5","#,##0.00","1,234.50")]:
            self.assertEqual(science_precision._simulate_excel_display(Decimal(value),fmt)[0],expected)

    def test_general_engineering_optional_zero_and_unsupported(self):
        self.assertEqual(table_formats.display("1.23000","General"),dict(displayedAs="1.23",displayStatus="general-preview"))
        self.assertEqual(table_formats.display("12345","##0.0E+0")["displayedAs"],"12.3E+3")
        self.assertEqual(table_formats.display("0","#")["displayedAs"],"")
        self.assertEqual(table_formats.display("45460","yyyy-mm-dd")["displayStatus"],"unsupported-format")

    def test_string_caches_phonetic_runs_and_shared_formula_origin(self):
        body=('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row>'
              '<c r="A1" t="inlineStr"><is><r><t>original</t></r><rPh sb="0" eb="8"><t>reading</t></rPh></is></c>'
              '<c r="B1" t="str"><f>" 01 "</f><v xml:space="preserve"> 01 </v></c>'
              '<c r="C1"><f t="shared" si="1" ref="C1:C3">A1*2</f><v>2</v></c>'
              '<c r="C2"><f t="shared" si="1"/><v>4</v></c><c r="C3"><f t="shared" si="1"/></c>'
              '</row></sheetData></worksheet>')
        out=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(fixtures()["measure.xlsx"])) as source, zipfile.ZipFile(out,"w") as dest:
            for n in source.namelist():
                dest.writestr(n,body.encode() if n=="xl/worksheets/sheet1.xml" else source.read(n))
        cells={c["ref"]:c for c in science_precision.inspect_xlsx_bytes(out.getvalue())["sheets"][0]["cells"]}
        self.assertEqual([cells[k]["rawValue"] for k in ["A1","B1","C2"]],["original"," 01 ","4"])
        self.assertEqual(cells["C2"]["sharedFormulaSource"],"C1")
        self.assertEqual((cells["C3"]["type"],cells["C3"]["displayStatus"]),("formula","uncached-formula"))

    def test_plotting_multiple_sheets_and_missing_values(self):
        from openpyxl import Workbook
        book=Workbook()
        for i,s in enumerate([book.active,book.create_sheet("Other")]):
            s.append(["time","signal"])
            for j in range(3):s.append([j, j+i if j!=1 else None])
        raw=io.BytesIO();book.save(raw);book.close()
        data=raw.getvalue();names=["Sheet!A","Sheet!B"]
        self.assertEqual(figure_tables.read(data,"a.xlsx",names)["pairs"],[["0","0"],["1",None],["2","2"]])
        with self.assertRaisesRegex(DataError,"同一工作表"):figure_tables.read(data,"a.xlsx",["Sheet!A","Other!B"])
        from workbench.science_plot import pairs
        with self.assertRaisesRegex(DataError,"第 2 行"):list(pairs(figure_tables.read(data,"a.xlsx",names)["pairs"]))

    def test_limited_preview_marks_partial_results(self):
        data=fixtures()
        for name in ("measure.xlsx","measure.csv"):
            result=table_precision.inspect(data[name],Path(name).suffix,limit=2)
            self.assertTrue(result["sheets"][0]["truncated"])

    def test_sav_overflow_and_missing_are_explicit(self):
        rows=[[dict(type="number",rawValue="123456.789",missing=None)],
              [dict(type="number",rawValue="99.0",missing="user",valueLabel="withheld")],
              [dict(type="missing",rawValue=None,missing="system")]]
        fields=[dict(name="signal",label="signal",format="F5.2")]
        with patch.object(table_precision,"run_sav_reader",return_value=dict(fields=fields,records=rows,rows=3,engine="fixture")):
            cells=table_precision.inspect(b"$FL2",".sav")["sheets"][0]["cells"][1:]
        self.assertEqual((cells[0]["rawValue"],cells[0]["displayStatus"]),("123456.789","field-width"))
        self.assertEqual((cells[1]["missing"],cells[1]["valueLabel"],cells[1]["displayedAs"]),("user","withheld","99.00"))
        self.assertEqual((cells[2]["missing"],cells[2]["rawValue"]),("system",None))
