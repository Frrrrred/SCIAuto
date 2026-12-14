import unittest
from xml.etree import ElementTree as ET
from workbench import panel_code as code

class AxisEdits(unittest.TestCase):
    base='axis("A", "x", 14)'
    label='axis("A", "x", 14, label="Time & lag (s)")'
    smaller='axis("A", "x", 10, label="Time & lag (s)")'
    italic='axis("A", "x", 10, label="Time & lag (s)", style="italic")'

    def test_sequential_edits_preserve_prior_choices(self):
        source=code.INITIAL
        for old,new,field in [(self.base,self.label,"label"),(self.label,self.smaller,"size"),(self.smaller,self.italic,"style")]:
            actual=code.patch_source(source,"A-x",new,field)
            self.assertEqual(actual,source.replace(old,new));source=actual

    def test_single_property_and_bounds(self):
        for line,field in [(self.smaller,"label"),(self.italic,"size"),(self.base,"size"),
                           ('axis("A","x",49)',"size"),('axis("A","x",5)',"size"),
                           ('axis("A","x",14, label="")',"label"),('axis("A","x",14, style="oblique")',"style"),
                           ('axis("B","x",10)',"size"),('axis("A","x",False)',"size"),
                           ('axis("A","x",14, label=3)',"label"),('axis("A","x",14, label="a", label="b")',"label"),
                           ('axis("A","x",14, other="x")',"label")]:
            with self.subTest(line=line),self.assertRaises(ValueError):
                code.patch_source(code.INITIAL,"A-x",line,field)
        for title in ("", "x"*97, "tab\tseparated", " "):
            import json
            line='axis("A","x",14,label='+json.dumps(title)+')'
            with self.assertRaises(ValueError):code.patch_source(code.INITIAL,"A-x",line,"label")
        for size in (6,48):self.assertIn(str(size),code.patch_source(code.INITIAL,"A-x",f'axis("A","x",{size})',"size"))

    def test_svg_checks_expected_value_and_other_content(self):
        old='<svg><text id="A-x" font-size="14">time</text><text id="B-x">time</text></svg>'
        new=old.replace('>time','>duration',1)
        code.only_axis_change(old,new,"A-x","label","duration")
        for bad in (old,new.replace("14","10"),new.replace("B-x","B-y"),new.replace("duration","other")):
            with self.assertRaises(ValueError):code.only_axis_change(old,bad,"A-x","label","duration")

    def test_archived_renderer_preserves_numeric_projection_and_escapes_caption(self):
        from workbench.panel_renderer import Drawing
        from workbench.panel_title_renderer import title_drawing
        drawing=title_drawing(Drawing)({})
        drawing.axis("A","x",10,label="Time & lag",style="italic")
        node=ET.fromstring(drawing.title("A","x",160,240,"time"))
        self.assertEqual((node.text,node.get("x"),node.get("font-size"),node.get("font-style")),("Time & lag","160","10","italic"))
        drawing.axis("A","x",10)
        self.assertNotIn("font-style",drawing.title("A","x",160,240,"time"))
