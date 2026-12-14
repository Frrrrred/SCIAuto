import unittest
from decimal import Decimal
from xml.etree import ElementTree as ET

from workbench import panel_region as region
from workbench import panel_region_renderer as render


class RegionRules(unittest.TestCase):
    def test_scope_and_ambiguity(self):
        bounds={"A-region":[0,320],"B-region":[320,640]}
        for rect,choice,works in [((40,280),None,True),((40,300),None,False),
                                  ((40,300),"A-region",True),((40,300),"B-region",False),
                                  ((340,50),"A-region",False)]:
            box=dict(x=rect[0],y=10,width=rect[1],height=50)
            if works: region.confirm(bounds,box,"A-region",choice)
            else:
                with self.assertRaises(ValueError):region.confirm(bounds,box,"A-region",choice)

    def test_program(self):
        source='panel("A", "observed")\n'
        line='region("A", "scale", 0, 12, 3)'
        changed,_=region.edit(source,"A-region",line,"scale")
        self.assertIn(line,changed)
        for bad in [line,'region("A", "scale", 5, 4, 1)','region("A", "scale", 0, 6, 0)',
                    'region("A", "scale", 0, 15, 2)','region("A", "scale", 0, 25, 1)',
                    'region("B", "scale", 0, 12, 3)','region("A", "scale", 0, 12, True)',
                    'region("A", "scale", 0, 12, 3, extra=1)','region("A","scale",0.0,12,3)',
                    'region("A", "layout", "right")','region("A", "scale", 0, float("inf"), 1)']:
            with self.assertRaises(ValueError,msg=bad):region.edit(changed,"A-region",bad,"scale")
        swapped,_=region.edit(changed,"A-region",'region("A","layout","right")',"layout")
        with self.assertRaises(ValueError):region.edit(swapped,"B-region",'region("B","layout","left")',"layout")
        back,_=region.edit(swapped,"B-region",'region("B","layout","right")',"layout")
        self.assertEqual(changed,back)
        other,_=region.edit(source,"B-region",'region("B","scale",-2,2,0.5)',"scale")
        self.assertIn("-2",other)

    def test_unselected_integrity(self):
        tree='<svg xmlns="http://www.w3.org/2000/svg"><g id="panel-A"/><g id="panel-B"/></svg>'
        after=ET.fromstring(tree)
        render.place_panels(after,"A","right")
        xml=ET.tostring(after,encoding="unicode")
        region.check(tree,xml,"A-region","layout",["right"])
        with self.assertRaises(ValueError):region.check(tree,xml.replace("panel-B","panel-C"),"A-region","layout",["right"])

    def test_domain_boundaries_and_step(self):
        for bad in ['region("A","scale",0,14,2,extra=1)','region("B","scale",0,14,2)']:
            with self.assertRaises(ValueError):region.parse(bad,"A-region","scale")
        for values in [[0,1,1],[-10,10,1],[0,1e-8,1e-8],[999999999,1000000000,1]]:
            region.validate_scale(values)
        for values in [[0,1,1e-9],[0,1000000001,1],[-1000000001,0,1],[0,1,float("inf")],
                       [0,2,-1],[0,0,1],[0,1,2],[0,21,1]]:
            with self.assertRaises(ValueError):region.validate_scale(values)

    def test_scale_geometry_and_legacy_scatter(self):
        from workbench.panel_renderer import Drawing
        data={"series":{"observed":[[1,2],[2,8]],"residual":[[1,-2],[2,2]]},
              "labels":{"x":"x","observed":"y","residual":"y"}}
        scene=Drawing(data)
        for name,series in (("A","observed"),("B","residual")):
            scene.panel(name,series)
            for axis in ("x","y"):scene.axis(name,axis,14)
        scene.legend("A","observed","y","upper-left")
        tree=ET.fromstring(scene.render())
        render.apply_region(tree,"A","scale",[0,12,3])
        A=render.group(tree,"A")
        self.assertEqual(A.find(render.NS+"polyline").get("points"),"56.00000,166.00000 262.00000,106.00000")
        render.apply_region(tree,"B","scale",[-2,2,1])
        B=render.group(tree,"B")
        self.assertEqual([Decimal(p.get("cy")) for p in B.findall(render.NS+"circle")],[186,66])
        render.apply_region(tree,"B","scale",[-3,3,1])
        self.assertEqual(len(B.findall("*[@id='B-y-ticks']")),1)
        with self.assertRaises(ValueError):render.apply_region(tree,"B","scale",[-1,3,1])
        render.place_panels(tree,"A","right")
        found=region.locations(ET.tostring(tree,encoding="unicode"),{"A-x":[160,240]})
        self.assertEqual(found["regionBounds"],{"A-region":[320,640],"B-region":[0,320]})
        self.assertEqual(found["axisTargets"]["A-x"],[480,240])
        self.assertEqual(found["legendTargets"]["A-observed-legend"],[386,52])
        self.assertEqual(found["curveTargets"]["A-observed-curve"][0],[376,166])
        render.place_panels(tree,"B","right")
        self.assertNotIn("transform",A.attrib)

    def test_archived_entry(self):
        import io,json
        from unittest.mock import patch
        from workbench.panel_renderer import Drawing
        from workbench.panel_code import INITIAL
        job={"source":INITIAL+'region("A","scale",0,12,3)\n',
             "data":{"series":{"observed":[[1,2],[2,8]],"residual":[[1,-2],[2,2]]},
                     "labels":{"x":"x","observed":"data","residual":"residual"}}}
        with patch("sys.stdin",io.StringIO(json.dumps(job))),patch("sys.stdout",new_callable=io.StringIO) as out:
            render.run_regions(Drawing)
        parsed=ET.fromstring(json.loads(out.getvalue())["svg"])
        self.assertEqual(parsed.find(".//*[@id='A-p1']").get("cy"),"166.00000")

    def test_dense_and_wide_ticks(self):
        node=ET.Element(render.NS+"g")
        render.scale_ticks(node,"B",Decimal(-10),Decimal(10),Decimal(1))
        ticks=node[0]
        labels=ticks.findall(render.NS+"text")
        self.assertEqual(len(ticks.findall(render.NS+"path")),21)
        self.assertEqual([int(n.text) for n in labels],list(range(-10,11,2)))
        self.assertTrue(all(abs(float(a.get("y"))-float(b.get("y")))>=10 for a,b in zip(labels,labels[1:])))
        self.assertEqual(render.tick_text(Decimal("-1000000000")),"-1e9")
        render.scale_ticks(node,"B",Decimal("10000000.1"),Decimal("10000000.2"),Decimal("0.1"))
        text=[n.text for n in node[0].findall(render.NS+"text")]
        self.assertEqual(text,["y = 10000000.1 + k × 0.1","0","1"])
        self.assertEqual([n[0].text for n in node[0].findall(render.NS+"path")],["10000000.1","10000000.2"])

