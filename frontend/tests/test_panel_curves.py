import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from workbench import panel_curve as curve
import test_panel_redraw


class CurveRules(unittest.TestCase):
    target="A-observed-curve"
    parent='panel("A", "observed")\npanel("B", "residual")\n'
    def test_one_field_and_identity(self):
        line='panel("A", "observed", line="dashed")'
        src,expected=curve.edit(self.parent,self.target,line,"line")
        self.assertEqual(src,self.parent.replace('panel("A", "observed")',line))
        self.assertEqual(expected,(self.target,"line","dashed"))
        for bad in [line.replace('"A"','"B"'),line.replace('"observed"','"residual"'),line.replace("dashed","solid"),line.replace("dashed","unknown"),line[:-1]+', color="#bb3300")',line.replace('line=', 'other='),line.replace('"dashed"','func()')]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):curve.edit(self.parent,self.target,bad,"line")
        for invalid in ('red','#ABC','#1234567','url(x)',17):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):curve.edit(self.parent,self.target,'panel("A","observed",color='+repr(invalid)+')',"color")
    def test_real_geometry(self):
        path=[[0,10],[10,0]]
        box=lambda x,y:dict(x=x,y=y,width=1,height=1)
        self.assertTrue(curve.intersects(path,box(5,5)))
        self.assertFalse(curve.intersects(path,box(2,2)))
        self.assertTrue(curve.intersects([[5,1],[5,8]],box(4,3)))
        self.assertFalse(curve.intersects([[5,1],[5,8]],box(6,3)))


class RendererTests(unittest.TestCase):
    def test_each_field_and_unrelated_change_rejected(self):
        from workbench.panel_renderer import Drawing
        from workbench.panel_curve_renderer import curve_drawing
        values={"series":{"observed":[[1,3],[2,5]],"residual":[[1,0],[2,0]]},
                "labels":{"x":"time","observed":"y","residual":"residual"}}
        plot=curve_drawing(Drawing)(values)
        for panel,series in (("A","observed"),("B","residual")):
            plot.panel(panel,series)
            for axis in ("x","y"):plot.axis(panel,axis,14)
            plot.legend(panel,series,"signal","upper-left")
        parent=plot.render()
        styles={}
        for field,value in (("line","dashed"),("color","#b7410e"),("marker","square"),("color","#654321"),("marker","circle"),("line","solid")):
            styles[field]=value
            plot.panel("A","observed",**styles)
            child=plot.render()
            curve.check(parent,child,"A-observed-curve",field,value)
            tree=ET.fromstring(child)
            line=tree.find(".//*[@id='A-observed-curve']")
            legend=tree.find(".//*[@id='A-observed-legend']")
            marks=[tree.find(".//*[@id='A-p1']"),tree.find(".//*[@id='A-p2']"),legend[1]]
            for segment in (line,legend[0]):
                self.assertEqual(segment.get("stroke-dasharray"),"6 3" if styles["line"]=="dashed" else None)
                self.assertEqual(segment.get("stroke"),styles.get("color","#28668c"))
            for mark in marks:
                self.assertEqual(mark.tag.split("}")[-1],"rect" if styles.get("marker")=="square" else "circle")
                self.assertEqual(mark.get("fill"),styles.get("color","#28668c"))
            for key in ("A-p1","B-residual-curve","A-observed-legend-label"):
                damaged=tree.find(".//*[@id='"+key+"']")
                damaged.set("opacity","0")
                with self.assertRaises(ValueError):curve.check(parent,ET.tostring(tree,encoding="unicode"),"A-observed-curve",field,value)
                del damaged.attrib["opacity"]
            parent=child


class Revisions(unittest.TestCase):
    setUp=test_panel_redraw.PanelRedraw.setUp
    def test_curve_then_legend_then_axis_replay(self):
        image=self.lib.data_figure(self.key,self.chat,self.item,self.sha,"a"*32,self.spec|{"method":"panel-lines"})["id"]
        doc=self.lib.panel_version(self.key,self.chat,image,None)
        original=doc;changes=[
            ("A-observed-curve","marker",'panel("A", "observed", marker="square")',(47,173,27,28)),
            ("A-observed-legend","label",'legend("A", "observed", "new", "upper-left")',(40,40,55,25)),
            ("A-x","size",'axis("A", "x", 20)',(98,224,100,32)),
            ("A-observed-curve","marker",'panel("A", "observed")',(47,173,27,28))]
        for i,(key,field,statement,area) in enumerate(changes,1):
            box=dict(zip(("x","y","width","height"),area))
            with patch("local_panel_model.propose",return_value=(statement,{"model":"local"})):
                doc=self.lib.panel_redraw(self.key,self.chat,image,doc["version"],key,box,{"field":field,"text":"test"},str(i)*32)
            self.assertEqual(doc["version"],self.lib.panel_replay(self.key,self.chat,image,doc["version"])["version"])
        self.assertTrue(ET.fromstring(doc["svg"]).find(".//*[@id='A-p1']").tag.endswith("circle"))
        self.assertEqual(original["svg"],self.lib.panel_version(self.key,self.chat,image,original["version"])["svg"])
