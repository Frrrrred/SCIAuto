"""Exercise the Excel reader used by precision previews and figure extraction."""
import io
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from workbench import figure_tables, ooxml_parts, science_molecules, table_formats, table_precision
from workbench.science_precision import inspect_xlsx_bytes


STYLES = (
    '<styleSheet><numFmts><numFmt numFmtId="164" formatCode="0.0"/></numFmts>'
    '<cellXfs><xf/><xf numFmtId="164"/><xf numFmtId="14"/><xf numFmtId="10"/></cellXfs>'
    '<dxfs><dxf><numFmt numFmtId="164" formatCode="0.000000"/></dxf></dxfs></styleSheet>'
)


def workbook(cells, *, styles=None, strings=None, extra=""):
    data = io.BytesIO()
    with ZipFile(data, "w") as out:
        out.writestr("xl/workbook.xml", '<workbook><sheets><sheet name="剂量"/></sheets></workbook>')
        out.writestr("xl/worksheets/s.xml", '<worksheet xmlns="urn:sheet"><sheetData><row>'
                     + cells + '</row></sheetData>' + extra + '</worksheet>')
        if styles is not None:
            out.writestr("xl/styles.xml", styles)
        if strings is not None:
            out.writestr("xl/sharedStrings.xml", '<sst xmlns="urn:main" xmlns:x="urn:ext">' + strings + '</sst>')
    return data.getvalue()


class XlsxPrecision(unittest.TestCase):
    def test_foreign_shared_strings_cannot_shift_indices_or_supply_text(self):
        data = workbook('<c r="A1" t="s"><v>0</v></c>',
                        strings='<x:si><x:t>辅助</x:t></x:si>'
                                '<si><x:t>跳过</x:t><r><x:t>误读</x:t><t>温</t></r><r><t>度</t></r></si>')
        self.assertEqual(inspect_xlsx_bytes(data)["sheets"][0]["cells"][0]["rawValue"], "温度")

    def test_only_base_style_children_define_format_codes_and_indices(self):
        for extra in ('<x:cellXfs><xf numFmtId="14"/></x:cellXfs>',
                      '<cellXfs><x:xf numFmtId="14"/></cellXfs>',
                      '<x:numFmts><numFmt numFmtId="164" formatCode="0%"/></x:numFmts>',
                      '<numFmts><x:numFmt numFmtId="164" formatCode="0%"/></numFmts>'):
            with self.subTest(extra=extra):
                styles = ('<styleSheet xmlns="urn:main" xmlns:x="urn:ext">'
                          '<numFmts><numFmt numFmtId="164" formatCode="0.0"/></numFmts>' + extra +
                          '<cellXfs><xf numFmtId="164"/></cellXfs></styleSheet>')
                data = workbook('<c r="A1"><v>0.06</v></c>', styles=styles)
                cell = inspect_xlsx_bytes(data)["sheets"][0]["cells"][0]
                self.assertEqual((cell["numberFormat"], cell["displayedAs"]), ("0.0", "0.1"))

    def test_formats_and_warnings_keep_unrounded_plot_values(self):
        data = workbook(
            '<c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>dose</t></is></c>'
            '<c r="C1" t="str"><v>date</v></c></row><row>'
            '<c r="A2"><v>1.00000000000002</v></c>'
            '<c r="B2" s="1"><f>A2/3</f><v>0.060000123456789</v></c>'
            '<c r="C2" s="2"><v>45000</v></c>', styles=STYLES,
            strings='<si><r><t>ti</t></r><rPh><t>reading</t></rPh><r><t>me</t></r></si>')
        result = table_precision.inspect(data, ".xlsx")
        cells = result["sheets"][0]["cells"]
        self.assertEqual([c["rawValue"] for c in cells[:3]], ["time", "dose", "date"])
        self.assertEqual(cells[4]["displayedAs"], "0.1")
        self.assertTrue(cells[4]["displayRounded"] and cells[4]["precisionMasked"])
        self.assertEqual(result["precisionWarnings"], [{
            "sheet": "剂量", "cell": "B2", "formula": "A2/3", "numberFormat": "0.0",
            "displayedAs": "0.1", "rawValue": "0.060000123456789", "relativeDistortion": 0.666663}])
        self.assertEqual(cells[5]["displayStatus"], "unsupported-format")
        plotted = figure_tables.read(data, "raw.xlsx", ["time", "dose"])
        self.assertEqual(plotted["pairs"], [["1.00000000000002", "0.060000123456789"]])
        self.assertFalse(plotted["fields"][2]["numeric"])

    def test_formula_cache_absence_is_distinct_from_explicit_empty_string(self):
        data = workbook(
            '<c r="A1" t="str"><f>LABEL()</f></c><c r="B1" t="str"><f>""</f><v/></c>'
            '<c r="C1" t="b"><f>1=1</f><v/></c><c r="D1"><f>2+2</f><v/></c><c r="E1"/>')
        result = science_molecules.parse_office_or_drawio(data, ".xlsx")
        cells = result["sheets"][0]["cells"]
        self.assertEqual([c["displayStatus"] for c in cells],
                         ["uncached-formula", "source", "uncached-formula", "uncached-formula", "empty"])
        self.assertEqual([c["displayedAs"] for c in cells], [None, "", None, None, None])
        self.assertEqual(cells[0]["type"], "formula")

    def test_shared_formula_origin_may_be_beyond_preview(self):
        data = workbook('<c r="B1"><f t="shared" si="9"/><v>7</v></c>'
                        '<c r="B2"><f t="shared" si="9" ref="B1:B2">A2*2</f><v>10</v></c>')
        sheet = inspect_xlsx_bytes(data, 1)["sheets"][0]
        self.assertTrue(sheet["truncated"])
        self.assertEqual([c["sharedFormulaSource"] for c in sheet["cells"]], ["B2"])
        self.assertFalse(inspect_xlsx_bytes(data, 2)["sheets"][0]["truncated"])

    def test_auxiliary_xml_is_not_an_observation(self):
        data = workbook('<c r="A1"><v>1</v><ext:v xmlns:ext="urn:other">200</ext:v></c>',
                        extra='<extLst><ext><c xmlns="urn:other" r="A2"><v>2</v></c></ext></extLst>')
        cells = inspect_xlsx_bytes(data)["sheets"][0]["cells"]
        self.assertEqual([(c["ref"], c["rawValue"]) for c in cells], [("A1", "1")])

    def test_no_ambiguous_formula_or_value_can_be_reported_as_a_measurement(self):
        for cells in ('<c r="A1"><f>A2</f><f>A3</f><v>1</v></c>',
                      '<c r="A1" t="inlineStr"><is><t>one</t></is><is><t>two</t></is></c>',
                      '<c r="A1"><v>1</v></c><c r="A1"><v>2</v></c>',
                      '<c r="A1"><f t="shared" si="1">2+1</f></c><c r="A2"><f t="shared" si="1">4</f></c>',
                      '<c r="B4"><v>not-a-number</v></c>', '<c r="D2"><v>' + "9"*1025 + '</v></c>'):
            with self.subTest(cells=cells[:60]), self.assertRaises(ValueError):
                inspect_xlsx_bytes(workbook(cells))

    def test_warnings_straddle_relative_and_absolute_thresholds_in_source_units(self):
        data = workbook('<c r="A1" s="1"><v>1.010101</v></c><c r="B1" s="1"><v>1.010102</v></c>'
                        '<c r="C1" s="1"><v>1e-12</v></c><c r="D1" s="1"><v>1.001e-12</v></c>',
                        styles=STYLES)
        warnings = inspect_xlsx_bytes(data)["precisionWarnings"]
        self.assertEqual([w["cell"] for w in warnings], ["B1", "D1"])

    def test_warning_text_counts_toward_the_shared_output_budget(self):
        raw = workbook('<c r="A1" s="1"><v>0.06</v></c>', styles=STYLES)
        result = inspect_xlsx_bytes(raw)
        cell = result["sheets"][0]["cells"][0]
        warning = result["precisionWarnings"][0]
        size = sum(len(s) for item in (cell, warning) for s in item.values() if isinstance(s, str))
        with patch.object(ooxml_parts, "MAX_OUTPUT_CHARS", size):
            self.assertEqual(inspect_xlsx_bytes(raw), result)
        with patch.object(ooxml_parts, "MAX_OUTPUT_CHARS", size - 1), self.assertRaisesRegex(ValueError, "输出文本"):
            inspect_xlsx_bytes(raw)

    def test_missing_shared_origin_and_unknown_format_are_not_guessed(self):
        raw = workbook('<c r="A1"><f t="shared" si="1"/><v>3</v></c>',
                       styles='<styleSheet><cellXfs><xf numFmtId="999"/></cellXfs></styleSheet>')
        cell = inspect_xlsx_bytes(raw)["sheets"][0]["cells"][0]
        self.assertEqual(cell["sharedFormulaSource"], "来源未登记")
        self.assertEqual((cell["numberFormat"], cell["displayStatus"]), ("numFmtId=999", "unsupported-format"))

    def test_preserves_source_text_and_non_numeric_types(self):
        data = workbook(
            '<c r="A1" t="str"><v> 01 </v></c><c r="B1" t="b"><v>0</v></c>'
            '<c r="C1" t="e"><v>#N/A</v></c><c r="D1" t="d"><v>2026-12-13</v></c>'
            '<c r="E1" t="inlineStr"><is><r><t> μg </t></r></is></c>')
        cells = inspect_xlsx_bytes(data)["sheets"][0]["cells"]
        self.assertEqual([c["type"] for c in cells], ["string", "boolean", "error", "date", "string"])
        self.assertEqual([c["displayedAs"] for c in cells], [" 01 ", "FALSE", "#N/A", "2026-12-13", " μg "])
        self.assertEqual(cells[1]["rawValue"], "0")

    def test_malformed_measurements_and_references_are_not_coerced(self):
        for cell in ('<c r="A1"><v>1_2</v></c>', '<c r="A1"><v>NaN</v></c>',
                     '<c r="A1"><v>Infinity</v></c>', '<c r="A1" t="bad"><v>2</v></c>',
                     '<c r="A1" t="b"><v>2</v></c>', '<c r="A1" t="s"><v>-1</v></c>',
                     '<c r="A1" t="s"><v>1</v></c>', '<c r="A1" s="-1"><v>3</v></c>',
                     '<c r="A1" s="4"><v>3</v></c>', '<c r="A1"><v>2</v><v>3</v></c>'):
            with self.subTest(cell=cell), self.assertRaises(ValueError):
                inspect_xlsx_bytes(workbook(cell, styles=STYLES, strings="<si><t>zero</t></si>"))

    def test_rounding_does_not_mask_small_changes_or_exact_percentages(self):
        data = workbook('<c r="A1" s="3"><v>0.125</v></c><c r="B1" s="3"><v>0.1250001</v></c>'
                        '<c r="C1" s="1"><v>1e-13</v></c>', styles=STYLES)
        with patch.object(table_formats, "decimal_text", wraps=table_formats.decimal_text) as formatter:
            result = inspect_xlsx_bytes(data)
        self.assertEqual(formatter.call_count, 3)
        cells = result["sheets"][0]["cells"]
        self.assertEqual([c["displayedAs"] for c in cells], ["12.50%", "12.50%", "0.0"])
        self.assertEqual([bool(c.get("displayRounded")) for c in cells], [False, True, True])
        self.assertEqual(result["precisionWarnings"], [])

    def test_public_limits_and_invalid_archive(self):
        data = workbook('<c r="A1"><v>3</v></c><c r="A2"><v>4</v></c>')
        for attr in ("MAX_CELLS", "MAX_NODES", "MAX_OUTPUT_CHARS"):
            with self.subTest(attr=attr), patch.object(ooxml_parts, attr, 1), self.assertRaises(ValueError):
                inspect_xlsx_bytes(data)
        with self.assertRaisesRegex(ValueError, "xlsx"):
            inspect_xlsx_bytes(b"not a workbook")
