import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from workbench import panel_legend as legend
import test_panel_redraw

class LegendRules(unittest.TestCase):
    base='legend("A", "observed", "signal", "upper-left")'
    rename='legend("A", "observed", "A & B", "upper-left")'
    def test_only_selected_field_and_series(self):
        source=self.base+'\nlegend("B", "residual", "signal", "upper-left")\n'
        new,property_=legend.edit(source,"A-observed-legend",self.rename,"label")
        self.assertEqual(new,source.replace(self.base,self.rename))
        self.assertEqual(property_,("A-observed-legend-label","label","A & B"))
        for bad in (self.base,self.rename.replace('upper-left','lower-left'),self.rename.replace('"observed"','"residual"'),self.rename.replace('"A"','"B"'),self.rename.replace('"A & B"','90')):
            with self.assertRaises(ValueError):legend.edit(source,"A-observed-legend",bad,"label")
    def test_invalid_properties(self):
        for line in [self.base.replace("upper-left","outside"),self.base.replace("signal"," "),self.base.replace("signal","测"*11),self.base.replace("signal","x"*21),self.base.replace('"signal"','call()'),self.base.replace('legend','other'),self.base[:-1]+', extra=1)',self.base.replace(', "upper-left"',', placement="upper-left"')]:
            with self.assertRaises(ValueError):legend.parse(line,"A-observed-legend")
        for s in ("测"*10,"x"*20):self.assertEqual(legend.parse(self.base.replace("signal",s),"A-observed-legend")["label"],s)

class DrawingTests(unittest.TestCase):
    def test_movement_and_independent_objects(self):
        from workbench.panel_renderer import Drawing
        drawing=Drawing({"series":{"observed":[[1,2],[2,5]],"residual":[[1,0],[2,0]]},
                         "labels":{"x":"time","observed":"signal","residual":"residual"}})
        for panel,series in legend.SERIES.items():
            drawing.panel(panel,series)
            for axis in ("x","y"):drawing.axis(panel,axis,14)
        self.assertEqual(legend.targets(drawing.render()),{})
        for panel,series in legend.SERIES.items():drawing.legend(panel,series,"A & B","upper-left")
        for corner,position in (("upper-left",[66,52]),("upper-right",[184,52]),("lower-left",[66,217]),("lower-right",[184,217])):
            drawing.legend("A","observed","A & B",corner)
            svg=drawing.render()
            self.assertEqual(legend.targets(svg),{"A-observed-legend":position,"B-residual-legend":[386,52]})
            tree=ET.fromstring(svg)
            for key in ("A-observed","B-residual"):
                self.assertEqual(tree.find(".//*[@id='"+key+"-legend-label']").text,"A & B")
                self.assertEqual(len(tree.find(".//*[@id='"+key+"-curve']").get("points").split()),2)
        with self.assertRaises(ValueError):legend.legend_anchor("A","translate(17 5)")
        source=legend.initialize("", "too long for the legend label")
        self.assertEqual(source.count('"Series"'),2)
        self.assertEqual(legend.initialize("", "valid").count('"valid"'),2)

class LegendVersions(unittest.TestCase):
    setUp=test_panel_redraw.PanelRedraw.setUp
    def test_move_then_select_new_location_and_duplicate(self):
        spec=self.spec|{"method":"panel-lines"}
        image=self.lib.data_figure(self.key,self.chat,self.item,self.sha,"a"*32,spec)["id"]
        read=lambda v:self.lib.panel_version(self.key,self.chat,image,v)
        parent=read(None)
        def box(x,y):return dict(x=x-12,y=y-10,width=24,height=20)
        a="A-observed-legend"; b="B-residual-legend"
        old,other=(parent["legendTargets"][k] for k in (a,b))
        def change(v,k,area,line,intent,field="position"):
            with patch("local_panel_model.propose",return_value=(line,{"model":"local"})) as model:
                result=self.lib.panel_redraw(self.key,self.chat,image,v,k,area,{"field":field,"text":"change"},intent*32)
                return result,model.call_count
        move='legend("A", "observed", "signal", "lower-right")'
        moved,count=change(parent["version"],a,box(*old),move,"b")
        self.assertEqual(count,1)
        self.assertEqual(change(parent["version"],a,box(*old),move,"b")[1],0)
        new=moved["legendTargets"][a];self.assertNotEqual(new,old)
        self.assertEqual(moved["legendTargets"][b],other)
        for area in (box(*old),box(*other),dict(x=0,y=1,width=640,height=250)):
            with patch("local_panel_model.propose",side_effect=AssertionError("选区应在请求前拒绝")),self.assertRaises(ValueError):
                self.lib.panel_redraw(self.key,self.chat,image,moved["version"],a,area,{"field":"label","text":"invalid"},"c"*32)
        renamed,_=change(moved["version"],a,box(*new),move.replace('"signal"','"A & B"'),"d","label")
        self.assertEqual(ET.fromstring(renamed["svg"]).find(".//*[@id='"+a+"-label']").text,"A & B")
        self.assertEqual(self.lib.panel_replay(self.key,self.chat,image,parent["version"])["version"],parent["version"])
