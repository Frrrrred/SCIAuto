import base64
import struct
import zlib
from workbench.notebook_png import decode_png, listed_result, valid_header, SIGNATURE
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from local_backend import Library
from workbench.notebook_bridge import Outputs
from workbench import interactive_kernel
from workbench.plot_data import DataError
from workbench.project import Busy

PNG="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg=="

class NotebookPng(unittest.TestCase):
    def test_preserves_png_and_marks_oversize(self):
        outputs=Outputs()
        def display(encoded):
            outputs.display("display_data",{"data":{"text/plain":"figure","image/png":encoded}})
        display(PNG)
        self.assertEqual(outputs.rows[0]["data"]["image/png"],PNG)
        display("x"*400000)
        self.assertTrue(outputs.truncated)
        self.assertNotIn("image/png",outputs.rows[-1]["data"])

    def test_atomic_export_preserves_human_file_and_serializes_contenders(self):
        from concurrent.futures import ThreadPoolExecutor
        from local_goal_files import publish_bytes
        from workbench.project import Project, Busy
        root = Path(self.enterContext(TemporaryDirectory()))/"project"
        with Project.create(root) as project:
            p = root/"chart.svg"
            p.write_bytes(b"human")
            identity = p.stat().st_ino
            with self.assertRaises(Busy):
                publish_bytes(project,p.name,b"other")
            self.assertEqual((identity,b"human"),(p.stat().st_ino,p.read_bytes()))
            def publish(value):
                try:
                    publish_bytes(project,"race.svg",value)
                    return True
                except Busy:
                    return False
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual(1,sum(pool.map(publish,[b"first",b"second"])))
            winner = (root/"race.svg").read_bytes()
            with ThreadPoolExecutor(2) as pool:
                self.assertEqual([True,True],list(pool.map(publish,[winner,winner])))
            self.assertIn(winner,(b"first",b"second"))

    def test_save_selected_output_only_and_refuse_old_revision(self):
        lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        project=lib.create("图像")
        def call(op,**args):return lib.notebook(project["id"],op,args)
        doc=call("add",code="display(image)",revision=0)
        cell=doc["cells"][0]["id"]
        output=Outputs()
        output.display("display_data",{"data":{"image/png":PNG}})
        with patch.object(interactive_kernel.Kernel,"execute",return_value=dict(status="ok",count=1,truncated=False,outputs=output.rows)):
            state=call("run",cell=cell,revision=1,intent=uuid4().hex)
        args=dict(cell=cell,revision=state["revision"],index=0)
        one=call("save-png",**args)
        payload=base64.b64decode(PNG)
        self.assertEqual((Path(project["workdir"])/one["file"]).read_bytes(),payload)
        self.assertEqual(call("save-png",**args)["file"],one["file"])
        with self.assertRaises(Busy):call("save-png",**dict(args,revision=0))
        for index in (-1,1,False):
            with self.assertRaises(DataError):call("save-png",**dict(args,index=index))

    def test_format_limits_and_chunk_integrity(self):
        raw=base64.b64decode(PNG)
        def check(data,budget=196608):
            return decode_png(base64.b64encode(data).decode("ascii"),budget)
        def chunk(tag,data):
            return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
        self.assertTrue(valid_header(raw[:33],33))
        self.assertFalse(valid_header(raw[:32],33))
        self.assertFalse(valid_header(raw,33))
        self.assertFalse(valid_header(b"x"+raw[1:],len(raw)))
        self.assertEqual(check(raw,len(raw)),raw)
        self.assertIsNone(check(raw,len(raw)-1))
        for invalid in (None,True,"!"):
            self.assertIsNone(decode_png(invalid))
        for width,height in ((0,1),(1,0),(8193,1),(1,8193),(2049,2048)):
            header=chunk(b"IHDR",struct.pack(">II",width,height)+raw[24:29])
            self.assertIsNone(check(SIGNATURE+header+raw[33:]))
        for width,height in ((8192,1),(1,8192),(2048,2048)):
            header=chunk(b"IHDR",struct.pack(">II",width,height)+raw[24:29])
            self.assertIsNotNone(check(SIGNATURE+header+raw[33:]))
        for invalid in (b"",raw[1:],raw[:-1],raw+b"x",raw[:33]+raw[-12:],raw[:-12]+chunk(b"IEND",b"x"),raw[:-13]+b"z"+raw[-12:]):
            self.assertIsNone(check(invalid))
        metadata=listed_result({"outputs":[{"data":{"image/png":PNG,"text/plain":"reference"}}]})
        self.assertNotIn("image/png",metadata["outputs"][0]["data"])
        self.assertEqual(metadata["outputs"][0]["data"]["text/plain"],"reference")
        self.assertEqual(metadata["outputs"][0]["pngSHA256"],__import__("hashlib").sha256(raw).hexdigest())

    def test_clear_resets_shared_cell_budget(self):
        outputs=Outputs()
        outputs.png_remaining=len(base64.b64decode(PNG))
        packet={"data":{"image/png":PNG}}
        outputs.display("display_data",packet)
        outputs.display("display_data",packet)
        self.assertIn("sciautoImageNotice",outputs.rows[-1]["metadata"])
        outputs.take({"msg_type":"clear_output","content":{}})
        outputs.display("display_data",packet)
        self.assertEqual(outputs.rows[-1]["data"]["image/png"],PNG)
