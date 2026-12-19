"""Offline CLI tests. Use a synthetic selected image and the real binary digest comparison."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from sciauto import __main__ as cli, windows_manager
from tools import local_edition as edition


class TrustedManager(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="CLI 测试 ")))
        self.exe = self.root/"CC Switch.exe"
        self.exe.write_bytes(b"synthetic executable")
        self.digest = hashlib.sha256(self.exe.read_bytes()).hexdigest()
        self.sums = self.root/"SHA256SUMS"
        self.catalog = self.enterContext(mock.patch.object(cli, "fetch_catalog", return_value=[]))
        self.enterContext(mock.patch.object(windows_manager.WindowsTCP, "__init__", return_value=None))
        self.enterContext(mock.patch.multiple(cli.WindowsManager, _listener_pid=lambda _:76,
            open_process=lambda *_:1, image_path=lambda *_:self.exe, close=lambda *_:True,
            check_listener=lambda _:None, create=True))

    def models(self, *flags):
        args = ["sciauto", "models", "--manager-exe", str(self.exe), *map(str, flags)]
        with mock.patch.object(sys,"argv",args), redirect_stdout(io.StringIO()) as output:
            cli.main()
        self.assertEqual(json.loads(output.getvalue()), dict(server_pid=76, port=15721, models=[]))

    def test_explicit_checksum_and_independent_filename_sources(self):
        self.models("--manager-sha256", self.digest)
        self.sums.write_text("a"*64+"  other.exe\r\n"+self.digest.upper()+" *"+self.exe.name, "utf-8-sig")
        self.models("--manager-sha256-file", self.sums)
        sidecar = self.root/(self.exe.name+".sha256")
        sidecar.write_text(self.digest+"\n")
        self.models("--manager-sha256-file", sidecar)
        release = self.root/"release.json"
        release.write_text(json.dumps({"sha256": {self.exe.name:self.digest}}))
        self.models("--manager-sha256-file", release)
        self.assertEqual(self.catalog.call_count, 4)

    def test_declared_file_digest_is_not_replaced_by_the_current_binary_digest(self):
        self.sums.write_text(f"{self.digest}  {self.exe.name}\n")
        self.exe.write_bytes(b"replacement")
        with self.assertRaises(windows_manager.ManagerIdentityError):
            self.models("--manager-sha256-file", self.sums)
        self.catalog.assert_not_called()

    def test_missing_or_ambiguous_trust_source_fails_closed(self):
        declaration = f"{self.digest}  {self.exe.name}\n"
        for text in ("", self.digest, self.digest+"  another.exe", declaration*2,
                     declaration+declaration.upper(), self.digest+"  subdir/"+self.exe.name,
                     self.digest+"  ..\\"+self.exe.name, "bad "+self.exe.name, "x"*1048577,
                     '{"sha256":{"CC Switch.exe":"bad","CC Switch.exe":"'+self.digest+'"}}',
                     json.dumps({"sha256":{self.exe.name:3}})):
            self.sums.write_text(text)
            with self.subTest(length=len(text)), self.assertRaises(ValueError):
                self.models("--manager-sha256-file", self.sums)
        with self.assertRaises(ValueError):
            self.models("--manager-sha256-file", self.exe)
        for opts in ((), ("--manager-sha256-file", self.sums, "--manager-sha256", self.digest)):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.models(*opts)
        self.catalog.assert_not_called()


class RecordedEdition(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.old = self.add("old")
        self.new = self.add("new")

    def add(self, value):
        files = {"sample.txt": hashlib.sha256(value.encode()).hexdigest()}
        revision = edition.digest(files)
        base = self.root/"versions"/revision
        (base/"product").mkdir(parents=True)
        (base/"product/sample.txt").write_bytes(value.encode())
        (base/"files.json").write_text(json.dumps(files))
        return revision

    def select(self, *opts):
        with mock.patch.object(sys,"argv",["edition","--root",str(self.root),"select",*opts]), \
             redirect_stdout(io.StringIO()) as log:
            edition.main()
        return log.getvalue().strip()

    def test_named_selection_preserves_legacy_and_checks_original_inventory(self):
        self.assertEqual(self.select(self.old), self.old)
        self.assertEqual(self.select(self.new), self.new)
        self.assertEqual(self.select("--record","current"), self.new)
        self.assertEqual(self.select("--record","previous"), self.old)
        saved = (self.root/"selection.json").read_bytes()
        (self.root/"versions"/self.new/"product/sample.txt").write_text("modified")
        with self.assertRaises(ValueError):
            self.select("--record","previous")
        self.assertEqual((self.root/"selection.json").read_bytes(), saved)

    def test_missing_current_must_not_end_up_selecting_previous(self):
        path = self.root/"selection.json"
        for value in (None, "", "../../broken", 123, []):
            path.write_text(json.dumps(dict(current=value, previous=self.new)))
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                self.select("--record","current")
            self.assertEqual(path.read_bytes(), before)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.select(self.old,"--record","previous")
