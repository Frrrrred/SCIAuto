import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,skipUnless
from uuid import uuid4
from local_backend import Library
from workbench.project import Busy
from workbench.plot_data import DataError

SOURCE="""import ipywidgets as w
from IPython.display import display
slider=w.IntSlider(value=2, min=0, max=10)
result=w.Label(value='4')
def recompute(change):
    print('sample',change['new'])
    result.value=str(slider.value**2)
slider.observe(recompute,names='value')
print('scale=1')
display(slider,result)"""


@skipUnless(os.environ.get("SCIAUTO_VERIFY_WIDGETS")=="1","本机固定镜像")
class LiveWidgetKernel(TestCase):
    def test_shared_bare_view_stale_input_and_portable_outputs(self):
        lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        proj=lib.create("核验控件")
        self.addCleanup(lib.notebooks.close_all)
        key=proj["id"]
        def call(op,**args):
            return lib.notebook(key,op,args)
        base=call("add",code=SOURCE,revision=0)
        one=base["cells"][0]["id"]
        def run(state,cell):
            return call("run",cell=cell,revision=state["revision"],intent=uuid4().hex)
        def update(state,cell,model,value):
            return call("widget",cell=cell,revision=state["revision"],epoch=state["epoch"],model=model,value=value,intent=uuid4().hex)
        def controls(state,index):
            return state["cells"][index]["metadata"]["sciauto"]["widgets"]["controls"]
        a=run(base,one)
        self.assertEqual(a["events"][0]["result"]["status"],"ok")
        b=call("add",code="print('calibration=3')\nslider",revision=a["revision"])
        two=b["cells"][1]["id"]
        both=run(b,two)
        model=controls(both,0)[0]["id"]
        self.assertEqual(controls(both,1)[0]["id"],model)
        with self.assertRaises(DataError):update(both,one,"wrong",3)
        with self.assertRaises(Busy):
            call("widget",cell=one,revision=both["revision"],epoch="wrong",model=model,value=3,intent=uuid4().hex)
        self.assertEqual(call("open")["events"],both["events"])
        changed=update(both,two,model,7)
        origin,shared=controls(changed,0),controls(changed,1)
        self.assertEqual((origin[0]["value"],origin[1]["value"],shared[0]["value"]),(7,"49",7))
        self.assertEqual(changed["cells"][0]["outputs"][0]["text"],"scale=1\n")
        self.assertEqual(changed["cells"][1]["outputs"][0]["text"],"calibration=3\n")
        self.assertTrue(any("sample 7" in r.get("text","") for r in changed["events"][0]["result"]["outputs"]))
        reset=call("restart",revision=changed["revision"])
        rebound=run(reset,one)
        self.assertEqual(controls(rebound,0)[1]["value"],"49")
        self.assertIn("sample 7", "".join(o.get("text","") for o in rebound["cells"][0]["outputs"]))
        second=run(rebound,two)
        self.assertEqual(controls(second,1)[0]["value"],7)
        self.assertNotEqual(model,controls(second,1)[0]["id"])
        from workbench import interactive_book
        exported=interactive_book.document(second["cells"])
        self.assertEqual(exported["cells"][2]["source"],"print('calibration=3')\nslider")
        self.assertEqual(exported["cells"][3]["metadata"]["sciauto"]["widgetParametersFor"],two)
