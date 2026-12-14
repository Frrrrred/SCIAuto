import base64
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from workbench import manuscript_driver as driver, research_engine


def wav_bytes(rate):
    stream=io.BytesIO()
    with wave.open(stream,"wb") as audio:
        audio.setparams((1,2,rate,0,"NONE","not compressed"))
        audio.writeframes(b"\0\0"*32)
    return stream.getvalue()


class ResearchTools(unittest.TestCase):
    def test_document_text_and_encrypted_or_image_only_pdf(self):
        reader=Mock()
        pdf=reader.return_value
        pdf.is_encrypted=False
        page=Mock();page.extract_text.return_value=" Value\n12 "
        pdf.pages=[page];pdf.metadata=SimpleNamespace(title="Paper",author="Lab")
        with patch.dict(sys.modules,{"pypdf":SimpleNamespace(PdfReader=reader)}):
            args={"data":"QQ=="}
            self.assertEqual({"title":"Paper","author":"Lab","pages":["Value 12"],"firstPageHeader":" Value\n12 ","metadataDoi":""},driver.pages(args))
            pdf.is_encrypted=True
            with self.assertRaisesRegex(ValueError,"未加密"):driver.pages(args)
            pdf.is_encrypted=False;page.extract_text.return_value=""
            with self.assertRaisesRegex(ValueError,"文字层"):driver.pages(args)

    def test_wave_validation(self):
        good=wav_bytes(16000)
        buf=driver.read_clip(base64.b64encode(good))
        self.assertEqual(b"\0\0"*32,buf)
        with self.assertRaisesRegex(ValueError,"16 kHz"):driver.read_clip(base64.b64encode(wav_bytes(8000)))

    def test_typst_failure_line_and_output(self):
        class TypstError(Exception):
            diagnostic="  ┌─ main.typ:3:4"
        binding=SimpleNamespace(TypstError=TypstError,compile=Mock(side_effect=TypstError("invalid")))
        with TemporaryDirectory() as tmp, patch.object(driver,"WORK",Path(tmp)),patch.dict(sys.modules,{"typst":binding}):
            self.assertEqual(3,driver.typst_build("main.typ",{"main.typ"})["error"]["line"])
            binding.compile.side_effect=None
            (Path(tmp)/"main.pdf").write_bytes(b"pdf")
            with patch("importlib.metadata.version",return_value="fixture"):
                self.assertEqual("cGRm",driver.typst_build("main.typ",{"main.typ"})["pdf"])

    def test_container_failure_and_flags(self):
        completed=SimpleNamespace(returncode=0,stdout=b'{"pages":[]}')
        with patch("workbench.research_engine.subprocess.run",return_value=completed) as app:
            self.assertEqual({"pages":[]},research_engine.run("pages",{}))
            cmd=app.call_args.args[0]
            self.assertEqual("none",cmd[cmd.index("--network")+1]);self.assertIn("--read-only",cmd)
            completed.stdout=b'{"failure":"bad input"}'
            with self.assertRaisesRegex(ValueError,"bad input"):research_engine.run("pages",{})
            completed.returncode=1
            with self.assertRaisesRegex(ValueError,"Docker"):research_engine.run("pages",{})
