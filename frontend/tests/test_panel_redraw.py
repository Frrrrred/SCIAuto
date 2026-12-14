import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET

from local_backend import Library
from workbench.project import Busy


class PanelRedraw(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        project=self.lib.create("双面板")
        self.key=project["id"]
        self.chat=self.lib.new_chat(self.key)["id"]
        data=b"time,signal\n1,2\n2,5\n3,4\n4,8\n"
        (Path(project["workdir"])/"pairs.csv").write_bytes(data)
        self.item=self.lib.members(self.key,"")["items"][0]
        self.sha=hashlib.sha256(data).hexdigest()
        self.spec=dict(x="time",y="signal",xUnit="s",yUnit="mV",method="panels")

    def generate(self):
        return self.lib.data_figure(self.key,self.chat,self.item,self.sha,"a"*32,self.spec)["id"]

    def test_new_revision_replays_without_changing_other_objects(self):
        figure=self.generate()
        old=self.lib.panel_version(self.key,self.chat,figure,None)
        self.assertEqual("14",ET.fromstring(old["svg"]).find(".//*[@id='A-x']").get("font-size"))
        box=dict(x=95,y=218,width=100,height=36)
        with patch("local_panel_model.propose",return_value=('axis("A", "x", 22)',{"model":"local-test","usage":{}})) as model:
            new=self.lib.panel_redraw(self.key,self.chat,figure,old["version"],"A-x",box,"只放大字号","b"*32)
            retry=self.lib.panel_redraw(self.key,self.chat,figure,old["version"],"A-x",box,"只放大字号","b"*32)
            self.assertEqual(new["version"],retry["version"])
            self.assertEqual(1,model.call_count)
        view=ET.fromstring(new["svg"])
        self.assertEqual("22",view.find(".//*[@id='A-x']").get("font-size"))
        view.find(".//*[@id='A-x']").set("font-size","14")
        self.assertEqual(ET.tostring(ET.fromstring(old["svg"])),ET.tostring(view))
        self.assertEqual(old["svg"],self.lib.panel_version(self.key,self.chat,figure,old["version"])["svg"])
        import base64, io, json, zipfile
        from workbench import panel_code
        for version in (old, new):
            bundle = self.lib.figure_package(self.key, self.chat, figure, version["version"])
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(bundle["base64"]))) as package:
                manifest = json.loads(package.read("manifest.json"))
                self.assertEqual(version["version"], manifest["version"])
                self.assertEqual(version["svg"].encode(), package.read("figure.svg"))
                self.assertEqual("isolated-container", manifest["environment"]["backend"])
                self.assertEqual(panel_code.IMAGE, manifest["environment"]["image"])
        self.assertEqual(hashlib.sha256(new["svg"].encode()).hexdigest(),self.lib.panel_replay(self.key,self.chat,figure,new["version"])["svgSha256"])
        self.assertEqual(new["svg"],self.lib.panel_version(self.key,self.chat,figure,None)["svg"])
        with self.assertRaises(Busy):self.lib.panel_redraw(self.key,self.chat,figure,old["version"],"A-x",box,"只放大字号","c"*32)
        with self.assertRaises(ValueError):self.lib.panel_redraw(self.key,self.chat,figure,new["version"],"B-x",box,"只放大字号","d"*32)
        with patch("local_panel_model.propose",return_value=('axis("B", "x", 24)',{})):
            with self.assertRaises(ValueError):self.lib.panel_redraw(self.key,self.chat,figure,new["version"],"A-x",box,"只放大字号","e"*32)
        self.assertEqual(new["svg"],self.lib.panel_version(self.key,self.chat,figure,None)["svg"])
