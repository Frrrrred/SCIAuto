"""Compile only the read-only inventory and exercise synthetic Windows files."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib


PROBE = r"""
using System;
using System.IO;
using System.Text;
internal static class Probe {
    static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        try {
            if (args[1] == "single") {
                using (var file = File.OpenRead(args[0]))
                    return UninstallInventory.SingleFile(file) ? 0 : 3;
            }
            if (args[1].StartsWith("hash-")) {
                UninstallInventory.Collect(args[0], args[1].Substring(5), (name, sha) => {
                    try {
                        using (File.Open(Path.Combine(args[0], name), FileMode.Open, FileAccess.Read, FileShare.None))
                            throw new InvalidOperationException("validator released the file before fingerprinting");
                    } catch (IOException) { }
                    Console.WriteLine(sha + " " + name);
                });
                return 0;
            }
            foreach (string path in UninstallInventory.Collect(args[0], args[1]))
                Console.WriteLine(path);
            return 0;
        } catch (IOException) { return 2; }
    }
}
"""
PROFILE = "webview2/EBWebView/Default"
START = ("[2026-12-17 19:02:03.004] pid=8496 desktop=Default "
         "Starting primary desktop host (trayMinimized=False, openBrowser=True)\r\n")
SIMPLE_MAGIC = 0xfcfb6d1ba7725c30


def write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def simple(folder):
    key = b"https://localhost/synthetic"
    prefix = hashlib.sha1(key).digest()[:8][::-1].hex()
    header = struct.pack("<QIIII", SIMPLE_MAGIC, 5, len(key), 0, 0)
    footer = struct.pack("<QIIII", 0xf4fa6f45970d41d8, 0, 0, 0, 0)
    meta = struct.pack("<QIQQIq", 0x656e74657220796f, 9, 0, 0, 0, 0)
    return [
        write(folder/"index", struct.pack("<QIIII", SIMPLE_MAGIC, 9, 0, 0, 0)),
        write(folder/"index-dir/the-real-index", struct.pack("<II", len(meta), zlib.crc32(meta)) + meta),
        write(folder/(prefix+"_0"), header + key + b"synthetic response" + footer*2),
        write(folder/(prefix+"_1"), header + key + b"more" + footer),
    ]


def block(folder):
    index = struct.pack("<II", 0xC103CAC3, 0x30000).ljust(368 + 65536*4, b"\0")
    paths = [write(folder/"index", index)]
    for i, size in enumerate((36, 256, 1024, 4096)):
        header = struct.pack("<IIhhiii", 0xC104CAC3, 0x20000, i, 0, size, 0, 1)
        paths.append(write(folder/f"data_{i}", header.ljust(8192+size, b"\0")))
    return paths


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class Inventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        source = Path(__file__).resolve().parents[1]/"desktop/UninstallInventory.cs"
        compiler = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        harness = write(work/"Probe.cs", PROBE.encode())
        cls.exe = work/"probe.exe"
        subprocess.run([compiler, "/nologo", "/langversion:5", "/codepage:65001",
                        "/out:"+str(cls.exe), source, harness], cwd=work, timeout=45, check=True)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root/"合成 状态"
        self.state.mkdir()
        self.profile = self.state/PROFILE
        self.log = self.state/"desktop-startup.log"

    def probe(self, category, path=None, code=0):
        proc = subprocess.run([self.exe, path or self.state, category], cwd=self.root,
                              capture_output=True, encoding="utf8", errors="replace", timeout=15)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc.stdout.splitlines()

    def test_only_exact_profile_folders_and_structured_entries(self):
        expected = simple(self.profile/"Cache/Cache_Data") + simple(self.profile/"Code Cache/js")
        expected += block(self.profile/"GPUCache")
        expected += simple(self.state/"webview2-012345abcdef/EBWebView/Default/Code Cache/wasm")
        for name in ("Cookies", "Service Worker/CacheStorage", "WebStorage", "IndexedDB", "Code Cache/misc"):
            simple(self.profile/name)
        for name in ("webview2-selftest-44", "webview2-session-12", "webview2-abcdef", "webview2-000000ABCDEF"):
            simple(self.state/name/"EBWebView/Default/Cache/Cache_Data")
        for name in ("experiments.json", "f_123456", "notes.txt", "data_17", "cache.zip", "extra/entry"):
            write(self.profile/"GPUCache"/name, b"own")
        before = {p: p.read_bytes() for p in self.state.rglob("*") if p.is_file()}
        self.assertCountEqual(self.probe("cache"), [str(p.relative_to(self.state)) for p in expected])
        self.assertEqual(self.probe("logs"), [])
        self.assertEqual({p: p.read_bytes() for p in self.state.rglob("*") if p.is_file()}, before)

    def test_pinned_file_fingerprints_match_complete_bytes(self):
        cache = simple(self.profile/"Code Cache/js") + block(self.profile/"GPUCache")
        for group, files in (("cache", cache), ("logs", [write(self.log, START.encode())])):
            expected = [hashlib.sha256(p.read_bytes()).hexdigest()+" "+str(p.relative_to(self.state)) for p in files]
            self.assertCountEqual(self.probe("hash-"+group), expected)

    def test_log_recognizes_launcher_and_rejects_mixed_records(self):
        start = ("[2026-12-17 19:02:04.005] pid=8496 desktop=Default "
                 f"CoreWebView2 initialized (143.0.1.2) dir={self.state}/webview2\r\n")
        write(self.log, (START + start.replace("/", "\\")).encode())
        for name in ("workbench.log", "host-pair.log", "test.log", "startup.log", "logs/desktop-startup.log",
                     "acceptance/desktop-startup.log", "desktop-startup.log.old"):
            write(self.state/name, START.encode())
        self.assertEqual(self.probe("logs"), [self.log.name])
        for raw in (b"experiment data", START.encode()+b"evidence\r\n", START.encode()+b"\xff",
                    START.replace("12-17", "13-99").encode(), START.replace("Starting", "Research").encode()):
            self.log.write_bytes(raw)
            self.assertEqual(self.probe("logs", code=2), [])

    def test_absent_unknown_and_abnormal_paths(self):
        self.assertEqual(self.probe("cache"), [])
        self.assertEqual(self.probe("logs", self.root/"missing"), [])
        self.probe("other", code=2)
        self.probe("cache", str(self.state)+"\\..\\"+self.state.name, code=2)
        self.probe("cache", "relative", code=2)
        self.probe("cache", str(self.state)+":ads", code=2)

    def test_single_file_for_transaction_and_category_excludes_links_and_extra_streams(self):
        self.probe("single", write(self.state/"local-server.lock", b""))
        write(self.log, START.encode())
        self.probe("single", self.log)
        linked = self.root/"external.log"
        os.link(self.log, linked)
        self.probe("single", self.log, code=3)
        self.probe("logs", code=2)
        linked.unlink()
        stream = Path(str(self.log)+":notes")
        stream.write_bytes(b"private evidence")
        self.probe("single", self.log, code=3)
        self.probe("logs", code=2)
        self.assertEqual(stream.read_bytes(), b"private evidence")

    def test_directory_junction_is_never_traversed(self):
        import _winapi
        outside = self.root/"other"
        simple(outside/"js")
        self.profile.mkdir(parents=True)
        _winapi.CreateJunction(str(outside), str(self.profile/"Code Cache"))
        self.probe("cache", code=2)
        self.assertEqual(len(list((outside/"js").iterdir())), 4)

    def test_recognized_names_do_not_authorize_arbitrary_data(self):
        entries = simple(self.profile/"Code Cache/js") + block(self.profile/"GPUCache")
        for path in entries:
            with self.subTest(name=path.name):
                raw = path.read_bytes()
                path.write_bytes(b"unrelated".ljust(len(raw), b"\0"))
                self.probe("cache", code=2)
                path.write_bytes(raw)
        entries[2].rename(entries[2].with_name("1234567890abcdef_0"))
        self.probe("cache", code=2)

    def test_declared_size_is_bounded_before_reading_file(self):
        write(self.log, START.encode())
        with self.log.open("ab") as f:
            f.truncate(17*1024*1024)
        self.probe("logs", code=2)

    def test_profile_limit_and_replaced_state_directory(self):
        import _winapi
        for i in range(25):
            (self.state/f"webview2-{i:012x}").mkdir()
        self.probe("cache", code=2)
        other = self.root/"other-state"
        self.state.rename(other)
        write(other/self.log.name, START.encode())
        _winapi.CreateJunction(str(other), str(self.state))
        self.probe("logs", code=2)

    def test_corrupt_framing_and_metadata_fail_closed(self):
        _, index, entry, _ = simple(self.profile/"Cache/Cache_Data")
        for path, offset in ((index, 4), (entry, -1), (entry, -48)):
            original = bytearray(path.read_bytes())
            changed = original.copy()
            changed[offset] ^= 1
            path.write_bytes(changed)
            self.probe("cache", code=2)
            path.write_bytes(original)
        os.link(entry, self.root/"reference.dat")
        self.probe("cache", code=2)
