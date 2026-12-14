"""Exercise the fixed page extractor without a Docker dependency in unit tests."""
import base64
import subprocess
from unittest import TestCase
from unittest.mock import patch
from workbench import pdf_blocks_driver as driver


class PhysicalPageTests(TestCase):
    def extract(self, xml):
        proc = subprocess.CompletedProcess([], 0, stdout=xml.encode())
        with patch.object(driver.subprocess, "run", return_value=proc) as call:
            result = driver.extract({"page": 7, "data": base64.b64encode(b"raw").decode()})
        cmd = call.call_args.args[0]
        self.assertEqual(["-f", "7", "-l", "7"], cmd[2:6])
        self.assertEqual(b"raw", call.call_args.kwargs["input"])
        return result

    def test_geometry_words_and_empty_page(self):
        block = '<block xMin="20" yMin="80" xMax="100" yMax="100"><line><word>Clear</word><word>sky.</word></line></block>'
        xml = '<doc xmlns="urn:pdf"><page width="200" height="400">'+block+'</page></doc>'
        self.assertEqual([dict(text="Clear sky.", top=80, height=20, box=[.1,.2,.5,.25])], self.extract(xml)["blocks"])
        for modified in (xml.replace(block, ""), xml.replace('width="200"', 'width="0"'),
                         xml.replace('yMax="100"', 'yMax="50"'), xml.replace("page", "other")):
            with self.subTest(modified=modified), self.assertRaises(ValueError):
                self.extract(modified)

    def test_engine_dispatch_and_container_error(self):
        import json
        from workbench import research_engine as engine
        args = {"page": 2, "data": "cmF3"}
        proc = subprocess.CompletedProcess([], 0, stdout=b'{"blocks":[]}')
        with patch.object(engine.subprocess, "run", return_value=proc) as call:
            self.assertEqual({"blocks":[]}, engine.run("blocks", args))
            cmd = call.call_args.args[0]
            self.assertIn(engine.OCR, cmd)
            self.assertIn("Extract numbered physical text blocks", cmd[-1])
            self.assertEqual(["blocks", args], json.loads(call.call_args.kwargs["input"]))
        for code, payload in ((1,b""),(0,b'{"failure":"extract failed"}')):
            with self.subTest(code=code), patch.object(engine.subprocess, "run", return_value=subprocess.CompletedProcess([], code, stdout=payload)), self.assertRaises(engine.DataError):
                engine.run("blocks", args)
