"""Read-only environment evidence from temporary launchers and synthetic metadata."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from workbench import dag_receipts, experiment_environment as environment, runtime_paths
from workbench.tools_pkg.execution_receipt import launcher_path_digest


_CUDA = ("CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER", "CUDA_PATH", "CUDA_HOME")


class Environment(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve() / "临时 PRIVATE_MACHINE"
        self.root.mkdir()
        self.python = self.root / "python.exe"
        self.python.write_bytes(b"local executable fixture")
        self.enterContext(patch.dict(os.environ, PRIVATE_TOKEN="never disclose", CONDA_PREFIX=str(self.root/"unrelated")))
        for key in _CUDA:
            os.environ.pop(key, None)
        for target in ("subprocess.Popen", "os.system", "socket.getaddrinfo", "socket.create_connection"):
            self.enterContext(patch(target, side_effect=AssertionError("must not probe anything")))

    def metadata(self, name, version="1.0", *, prefix=None):
        folder = (prefix or self.root) / "conda-meta"
        folder.mkdir(exist_ok=True, parents=True)
        path = folder/(name+"-"+version+"-0.json")
        path.write_text(json.dumps(dict(name=name, version=version, build="0", channel="PRIVATE_CHANNEL",
                                        url="https://user:PRIVATE_TOKEN@example.invalid")), encoding="utf8")
        return path

    def inspect(self, launcher=None):
        path = self.python if launcher is None else launcher
        snapshot = environment.capture(path)
        encoded = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, allow_nan=False)
        self.assertEqual(json.loads(encoded), snapshot)
        for secret in ("PRIVATE", "https:", str(self.root), "conda-meta", "never disclose"):
            self.assertNotIn(secret, encoded)
        body = {k:v for k,v in snapshot.items() if k != "environmentSha256"}
        self.assertEqual(snapshot["environmentSha256"], dag_receipts.digest(body))
        self.assertEqual(snapshot["launcherStamp"], runtime_paths.python_launcher_stamp(path))
        self.assertEqual(snapshot["launcherPathSha256"], launcher_path_digest(path))
        self.assertEqual(snapshot["cudaConfigSha256"], dag_receipts.digest({k:os.environ.get(k) for k in _CUDA}))
        return snapshot

    def test_real_current_python_binary_and_version_without_starting_another_process(self):
        snapshot = self.inspect(sys.executable)
        self.assertEqual(snapshot["schemaVersion"], 1)
        self.assertEqual(snapshot["pythonVersion"], ".".join(map(str, sys.version_info[:3])))
        self.assertEqual(snapshot["platform"], sys.platform if sys.platform in ("win32","linux","darwin") else "other")
        self.assertEqual(snapshot["executableSha256"], sha256(Path(sys.executable).read_bytes()).hexdigest())

    def test_stable_absent_prefix_does_not_follow_unrelated_conda_or_create_files(self):
        self.metadata("PRIVATE_PACKAGE", prefix=self.root/"unrelated")
        before = {p:p.stat().st_mtime_ns for p in self.root.rglob("*")}
        first = self.inspect()
        self.assertEqual(first, self.inspect(str(self.python)))
        self.assertIsNone(first["pythonVersion"])
        self.assertEqual(first["condaStatus"], "absent")
        self.assertEqual(first["condaCount"], 0)
        self.assertIsNone(first["condaSha256"])
        self.assertEqual(first["cudaVisibility"], "unset")
        self.assertEqual(before, {p:p.stat().st_mtime_ns for p in self.root.rglob("*")})
        self.assertEqual(set(first), {"schemaVersion","launcherStamp","launcherPathSha256","executableSha256",
            "pythonVersion","platform","condaStatus","condaCount","condaSha256","cudaVisibility",
            "cudaConfigSha256","environmentSha256"})

    def test_same_stat_different_executable_bytes_changes_environment(self):
        first = self.inspect()
        stamp = self.python.stat()
        self.python.write_bytes(b"x"*stamp.st_size)
        os.utime(self.python, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        second = self.inspect()
        self.assertEqual(first["launcherStamp"], second["launcherStamp"])
        self.assertNotEqual(first["executableSha256"], second["executableSha256"])
        self.assertNotEqual(first["environmentSha256"], second["environmentSha256"])

    def test_prefix_layout_and_metadata_digest_without_reading_history_or_names_in_response(self):
        one = self.metadata("PRIVATE_PACKAGE")
        self.metadata("other")
        history = one.parent/"history"
        history.write_text("PRIVATE_TOKEN")
        for layout in ("bin/python", "Scripts/python.exe", "python.exe"):
            path = self.root/layout
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"dummy")
            with self.subTest(layout=layout):
                report = self.inspect(path)
                self.assertEqual((report["condaStatus"], report["condaCount"]), ("present", 2))
                self.assertRegex(report["condaSha256"], "^[a-f0-9]{64}$")
        history.write_text("ignored change")
        self.assertEqual(report, self.inspect())
        data = json.loads(one.read_bytes())
        one.write_text(json.dumps(dict(data, build="1")))
        changed = self.inspect()
        self.assertNotEqual(changed["condaSha256"], report["condaSha256"])
        self.assertNotEqual(changed["environmentSha256"], report["environmentSha256"])

    def test_unknown_metadata_never_reported_as_absent_or_a_partial_digest(self):
        folder = self.root/"conda-meta"
        folder.mkdir()
        self.assert_unknown()
        path = self.metadata("a")
        for body in (b"", b"PRIVATE", b"[]", b"{}", b'{"name":"a","version":"1","build":"x","name":"b"}'):
            with self.subTest(body=body):
                path.write_bytes(body)
                self.assert_unknown()
        path.write_bytes(self.metadata("b").read_bytes())
        self.assert_unknown()

    def test_conda_digest_covers_exact_bytes_sorted_by_casefolded_package(self):
        records = [self.metadata("Beta"), self.metadata("alpha")]
        expected = dag_receipts.digest({"beta": sha256(records[0].read_bytes()).hexdigest(),
                                        "alpha": sha256(records[1].read_bytes()).hexdigest()})
        ordered = self.inspect()
        self.assertEqual(ordered["condaSha256"], expected)
        original = environment.fs.entries
        with patch.object(environment.fs, "entries", lambda fd: reversed(list(original(fd)))):
            self.assertEqual(self.inspect(), ordered)
        records[0].write_bytes(records[0].read_bytes() + b"\n")
        self.assertNotEqual(self.inspect()["condaSha256"], expected)

    def assert_unknown(self):
        snapshot = self.inspect()
        self.assertEqual(snapshot["condaStatus"], "unverified")
        self.assertIsNone(snapshot["condaCount"])
        self.assertIsNone(snapshot["condaSha256"])

    def test_record_size_total_budget_and_directory_limits_fail_closed(self):
        a, b = self.metadata("a"), self.metadata("b")
        total = a.stat().st_size + b.stat().st_size
        for name, bound in (("MAX_ENTRIES", 1), ("MAX_RECORD_BYTES", a.stat().st_size-1),
                            ("MAX_METADATA_BYTES", total-1)):
            with self.subTest(limit=name), patch.object(environment, name, bound):
                self.assert_unknown()
        with patch.object(environment, "MAX_ENTRIES", 2), patch.object(environment, "MAX_METADATA_BYTES", total):
            self.assertEqual(self.inspect()["condaCount"], 2)

    def test_cuda_is_only_configuration_and_raw_values_never_leave_the_process(self):
        original = self.inspect()
        for key, value, expected in (("CUDA_VISIBLE_DEVICES","","disabled"), ("CUDA_VISIBLE_DEVICES","-1","disabled"),
                                     ("NVIDIA_VISIBLE_DEVICES","none","disabled"), ("NVIDIA_VISIBLE_DEVICES","void","disabled"),
                                     ("CUDA_VISIBLE_DEVICES","GPU-PRIVATE-123","configured"),
                                     ("CUDA_PATH","C:/PRIVATE_TOOLKIT","configured"),
                                     ("CUDA_DEVICE_ORDER","PCI_BUS_ID","configured")):
            with self.subTest(key=key, value=value), patch.dict(os.environ, {key:value}):
                snapshot = self.inspect()
                self.assertEqual(snapshot["cudaVisibility"], expected)
                self.assertNotEqual(snapshot["environmentSha256"], original["environmentSha256"])
        with patch.dict(os.environ, {"UNRELATED":"PRIVATE"}):
            self.assertEqual(original, self.inspect())

    def test_bad_launchers_and_changed_identity_do_not_leak_local_paths(self):
        empty = self.root/"PRIVATE"
        empty.touch()
        for launcher in (None, "", "python", self.root/"PRIVATE_MISSING", empty, self.root, self.root/".."/"python"):
            with self.subTest(kind=type(launcher)), self.assertRaises(ValueError) as error:
                environment.capture(launcher)
            self.assertNotIn("PRIVATE", str(error.exception))
        with patch.object(environment, "MAX_EXECUTABLE_BYTES", 2), self.assertRaises(ValueError):
            environment.capture(self.python)
        with patch.object(runtime_paths, "python_launcher_stamp", side_effect=["a"*64,"b"*64]), self.assertRaises(ValueError):
            environment.capture(self.python)

    def test_chunked_read_is_bounded_and_does_not_accept_premature_eof(self):
        actual = os.read
        with patch.object(environment, "CHUNK", 3), patch.object(os, "read", wraps=actual) as read:
            result = self.inspect()
            self.assertGreater(read.call_count, 2)
            self.assertTrue(all(args[1] <= 3 for args, _ in read.call_args_list))
            self.assertEqual(result["executableSha256"], sha256(self.python.read_bytes()).hexdigest())
        with patch.object(os, "read", return_value=b""), self.assertRaises(ValueError):
            environment.capture(self.python)
        from io import BytesIO
        growing = BytesIO(self.python.read_bytes() + b"!")
        with patch.object(os, "read", side_effect=lambda fd, n: growing.read(n)), self.assertRaises(ValueError):
            environment.capture(self.python)

    def test_hardlinked_metadata_is_not_a_verified_inventory(self):
        path = self.metadata("a")
        (self.root/"outside").hardlink_to(path)
        self.assert_unknown()

    def test_directory_with_json_suffix_and_non_directory_metadata_are_unverified(self):
        path = self.root/"conda-meta"
        path.write_bytes(b"PRIVATE")
        self.assert_unknown()
        path.unlink()
        self.metadata("a")
        (path/"unexpected.json").mkdir()
        self.assert_unknown()

    def test_changed_or_removed_record_mid_scan_yields_no_partial_evidence(self):
        original = environment.fs.entries
        for change in ("remove", "change", "add"):
            path = self.metadata("a")

            def changed(directory):
                yield from original(directory)
                if change == "remove":
                    path.unlink()
                elif change == "change":
                    path.write_bytes(b"PRIVATE")
                else:
                    self.metadata("b")

            with self.subTest(change=change), patch.object(environment.fs, "entries", changed):
                self.assert_unknown()

    def test_changed_configuration_or_launcher_stat_during_scan_invalidates_capture(self):
        def changed(path):
            os.environ["CUDA_HOME"] = "PRIVATE"
            return "absent", 0, None

        with patch.object(environment, "_conda", changed), self.assertRaises(ValueError):
            environment.capture(self.python)
        original = os.fstat
        reference = self.python.stat()
        calls = 0

        def replaced(fd):
            nonlocal calls
            current = original(fd)
            if os.path.samestat(current, reference):
                calls += 1
                if calls > 2:
                    return self.root.stat()
            return current

        with patch.object(os, "fstat", replaced), self.assertRaises(ValueError):
            environment.capture(self.python)

    def test_stable_binary_size_limits_and_no_oversized_cuda_config(self):
        with patch.object(environment, "MAX_EXECUTABLE_BYTES", self.python.stat().st_size):
            self.inspect()
        with patch.object(os, "environ", {"CUDA_PATH": "x"*32769}), self.assertRaises(ValueError):
            environment.capture(self.python)
        with patch.object(os.path, "samestat", return_value=False), self.assertRaises(ValueError):
            environment.capture(self.python)

    def test_excessive_depth_or_root_path_rejected_without_opening_root(self):
        with patch.object(environment.fs, "path_fd", side_effect=AssertionError("opened root")):
            for path in (self.root.anchor, self.root.joinpath(*(["d"] * 128), "python")):
                with self.assertRaises(ValueError):
                    environment.capture(path)

    @skipUnless(os.name == "nt", "Windows local volumes and junctions")
    def test_network_drive_and_indirect_directory_rejected(self):
        with patch.object(environment.fs.kernel, "GetDriveTypeW", return_value=4), self.assertRaises(ValueError):
            environment.capture(self.python)
        with patch.object(environment.rule_files, "is_directory", return_value=False), self.assertRaises(ValueError):
            environment.capture(self.python)

    @skipUnless(os.name == "nt", "Windows path namespace")
    def test_network_and_device_path_names_rejected_before_any_stat(self):
        with patch.object(os, "stat", side_effect=AssertionError("remote lookup")):
            for launcher in (r"\\example.invalid\share\python.exe",r"\\?\UNC\example.invalid\share\python.exe",
                             r"\\.\pipe\program",r"C:\tmp\python.exe:alternate"):
                with self.subTest(launcher=launcher), self.assertRaises(ValueError):
                    environment.capture(launcher)

    @skipUnless(os.name == "posix", "POSIX launcher aliases")
    def test_symlink_launcher_preserves_venv_location_while_hashing_target(self):
        target = self.root/"env/bin/python"
        target.parent.mkdir(parents=True)
        target.symlink_to(self.python)
        self.metadata("a", prefix=self.root/"env")
        linked = self.inspect(target)
        direct = self.inspect()
        self.assertEqual(linked["condaStatus"], "present")
        self.assertNotEqual(linked["launcherStamp"], direct["launcherStamp"])
        self.assertEqual(linked["executableSha256"], direct["executableSha256"])
