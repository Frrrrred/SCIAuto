"""Synthetic wheels only. No installs, kernel processes, Docker, or access to user projects."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from release.desktop import science_bundle as bundle


def wheel(folder, name, *, version="1.0", requires="", target="py3-none-any"):
    stem = f"{name}-{version}"
    path = folder / f"{stem}-{target}.whl"
    dist = f"{stem}.dist-info"
    with zipfile.ZipFile(path, "w") as archive:
        meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
        if requires:
            meta += f"Requires-Dist: {requires}\n"
        archive.writestr(f"{dist}/METADATA", meta)
        archive.writestr(f"{dist}/WHEEL", f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {target}\n")
        archive.writestr(f"{dist}/RECORD", "")
        archive.writestr(f"{name}/__init__.py", "raise RuntimeError('never import at verification')")
    return path


class ScienceBundle(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="移动 环境 ")))
        self.wheels = self.root / "wheels"
        self.wheels.mkdir()
        self.dest = self.root / "transfer"
        self.target = self.root / "project python"
        for name in ("numpy", "scipy", "pandas", "matplotlib"):
            wheel(self.wheels, name)
        self.lock = self.dest / "science-lock.json"

    def export(self, notebook=False):
        return bundle.export_bundle(self.wheels, self.dest, notebook=notebook, trusted=True)["sha256"]

    def test_offline_dry_run_cannot_use_installed_packages_or_run_wheels(self):
        wheel(self.wheels, "scipy", requires="numpy>=1")
        digest = self.export()
        lock = json.loads(self.lock.read_bytes())
        self.assertEqual(hashlib.sha256(self.lock.read_bytes()).hexdigest(), digest)
        self.assertNotIn(str(self.root), self.lock.read_text(encoding="utf8"))
        self.assertEqual(lock["profile"]["python"], ".".join(map(str, sys.version_info[:2])))
        self.assertEqual(len(lock["wheels"]), 4)
        with contextlib.redirect_stdout(io.StringIO()) as report:
            bundle.main(["verify", str(self.dest), "--sha256", digest])
        self.assertEqual(json.loads(report.getvalue())["action"], "verify")
        self.assertFalse(self.target.exists())

    def test_refuse_missing_or_conflicting_requirements(self):
        for required in ("numpy>1000", "package-never-supplied>=1"):
            with self.subTest(required=required):
                wheel(self.wheels, "scipy", requires=required)
                with self.assertRaisesRegex(ValueError, "依赖"):
                    self.export()
                self.assertFalse(self.dest.exists())

    def test_missing_notebook_and_duplicate_names(self):
        with self.assertRaisesRegex(ValueError, "ipykernel"):
            self.export(notebook=True)
        wheel(self.wheels, "numpy", version="2")
        with self.assertRaisesRegex(ValueError, "重复"):
            self.export()

    def test_reject_mixed_files_links_and_url_dependencies_before_pip(self):
        with patch.object(bundle.subprocess, "run", side_effect=AssertionError("unexpected process")):
            secret = self.wheels / "account.json"
            secret.touch()
            with self.assertRaises(ValueError):
                self.export()
            secret.unlink()
            cover = self.wheels / "numpy-1.0-py3-none-any.whl"
            os.link(cover, self.root / "outside")
            with self.assertRaises(ValueError):
                self.export()
            cover.unlink()
            wheel(self.wheels, "numpy", requires="some-name @ https://example.invalid/local.whl")
            with self.assertRaisesRegex(ValueError, "URL"):
                self.export()
            self.assertFalse(self.dest.exists())

    def test_wrong_architecture(self):
        wheel(self.wheels, "extra", target="cp39-cp39-invalid")
        with self.assertRaises(ValueError):
            self.export()

    def test_invalid_hash_or_target_must_not_create_or_replace_environment(self):
        digest = self.export()
        with patch.object(bundle.subprocess, "run", side_effect=AssertionError("unexpected process")):
            with self.assertRaises(ValueError):
                bundle.verify_bundle(self.dest, "a" * 64)
            with self.assertRaises(ValueError):
                bundle.import_bundle(self.dest, digest, self.target, trusted=False)
            self.target.mkdir()
            original = self.target / "keep"
            original.touch()
            with self.assertRaises(FileExistsError):
                bundle.import_bundle(self.dest, digest, self.target, trusted=True)
            self.assertTrue(original.is_file())
            with self.assertRaises(FileExistsError):
                self.export()
            with (next(self.dest.glob("*.whl"))).open("ab") as out:
                out.write(b"changed")
            with self.assertRaises(ValueError):
                bundle.import_bundle(self.dest, digest, self.root / "other", trusted=True)
            self.assertFalse((self.root / "other").exists())

    def test_notebook_and_private_stage_race(self):
        for key in ("ipykernel", "jupyter_client", "nbformat"):
            wheel(self.wheels, key)
        digest = self.export(notebook=True)
        self.assertTrue(json.loads(self.lock.read_bytes())["notebook"])
        original = next(self.dest.glob("*.whl"))
        snapshot = original.read_bytes()

        def fake_import(directory, venv, lock):
            original.write_bytes(b"changed")
            self.assertEqual((directory / original.name).read_bytes(), snapshot)
            self.assertNotEqual(directory, self.dest)
            self.assertTrue(lock["notebook"])
            raise ValueError("probe failed")

        with patch.object(bundle, "_install", side_effect=fake_import):
            with self.assertRaisesRegex(ValueError, "probe failed"):
                bundle.import_bundle(self.dest, digest, self.target, trusted=True)
        self.assertFalse((self.target / bundle.READY).exists())

    def test_only_offline_pip_with_scrubbed_env(self):
        with patch.dict(os.environ, {"PIP_EXTRA_INDEX_URL": "secret", "API_KEY": "private"}), \
                patch.object(bundle.subprocess, "run", return_value=type("Result", (), {"returncode": 0, "stdout": b""})) as run:
            bundle._install(self.wheels, self.target, {"notebook": False, "wheels": []})
        commands = [item.args[0] for item in run.call_args_list]
        install, = [cmd for cmd in commands if "install" in cmd]
        for flag in ("--no-deps", "--no-index", "--require-hashes", "--only-binary=:all:",
                     "--disable-pip-version-check", "--no-input", "--isolated"):
            self.assertIn(flag, install)
        self.assertTrue(any("check" in line for line in commands))
        for call in run.call_args_list:
            self.assertNotIn("PIP_EXTRA_INDEX_URL", call.kwargs["env"])
            self.assertNotIn("API_KEY", call.kwargs["env"])
            self.assertEqual(call.kwargs["env"]["PIP_CONFIG_FILE"], os.devnull)

    def test_explicit_authorization(self):
        with self.assertRaises(ValueError):
            bundle.export_bundle(self.wheels, self.dest)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            bundle.main(["import", str(self.dest), "--venv", str(self.target), "--sha256", "1" * 64])
        self.assertFalse(self.dest.exists())

    def test_export_writes_independent_verification_file_and_cli_accepts_it(self):
        proof = self.root / "外部途径" / "trusted.science-trust.json"
        proof.parent.mkdir()
        with patch.object(bundle, "_resolve"), contextlib.redirect_stdout(io.StringIO()) as out:
            bundle.main(["export", str(self.dest), "--wheels", str(self.wheels),
                         "--trusted-wheels", "--verification-file", str(proof)])
            for_export = json.loads(out.getvalue())
            self.assertNotIn(str(self.root), proof.read_text(encoding="utf8"))
            self.assertLess(proof.stat().st_size, 2048)
            self.assertEqual(json.loads(proof.read_bytes())["manifestSHA256"], for_export["sha256"])
            self.assertFalse((self.root / "transfer.science-trust.json").exists())
            bundle.main(["verify", str(self.dest), "--verification-file", str(proof)])
            self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["trustSource"], "file")

    def test_proof_is_not_overwritten_hidden_in_wheels_or_imported_through_link(self):
        proof = self.root / "transfer.science-trust.json"
        proof.write_bytes(b"user-owned")
        with self.assertRaises(FileExistsError):
            self.export()
        self.assertEqual(proof.read_bytes(), b"user-owned")
        self.assertFalse(self.dest.exists())
        with self.assertRaises(ValueError):
            bundle.export_bundle(self.wheels, self.dest, trusted=True, verification_file=self.wheels / "file.json")
        proof.unlink()
        with patch.object(bundle, "_resolve"):
            self.export()
        link = self.root / "link.json"
        os.link(proof, link)
        with self.assertRaises(ValueError):
            bundle.main(["verify", str(self.dest), "--verification-file", str(link)])

    def test_reject_bad_verification_data_without_reading_wheels(self):
        with patch.object(bundle, "_resolve"):
            self.export()
        proof = self.root / "transfer.science-trust.json"
        original = proof.read_bytes()
        for data in (self.lock.read_bytes(), b"{}", b" " * 2049, original + b" ", original.replace(b"1", b"2")):
            proof.write_bytes(data)
            with self.subTest(size=len(data)), patch.object(bundle, "_snapshot", side_effect=AssertionError), \
                    self.assertRaises(ValueError):
                bundle.main(["verify", str(self.dest), "--verification-file", str(proof)])

    def test_file_verified_import_cli_matches_readiness_receipt_and_check(self):
        proof = self.root / "transfer.science-trust.json"
        with patch.object(bundle, "_resolve"), patch.object(bundle, "_install"), patch.object(bundle, "_run") as probe:
            self.export()
            probe.return_value = json.dumps(dict.fromkeys(sorted(bundle.SCIENCE), "1.0")).encode()
            args = [str(self.dest), "--verification-file", str(proof), "--venv", str(self.target)]
            with contextlib.redirect_stdout(io.StringIO()) as out:
                bundle.main(["import", *args, "--trusted-wheels"])
            result = json.loads(out.getvalue())
            self.assertEqual(result["trustSource"], "file")
            self.assertEqual(json.loads((self.target / bundle.READY).read_bytes()), result)
            with contextlib.redirect_stdout(io.StringIO()) as check:
                bundle.main(["check", *args])
            self.assertEqual(json.loads(check.getvalue())["trustSource"], "file")

    def test_receipt_requires_successful_real_inventory_and_bound_interpreter(self):
        compile(bundle._PROBE, "<science-probe>", "exec")
        with patch.object(bundle, "_resolve"), patch.object(bundle, "_install"), \
                patch.object(bundle, "_run") as probe:
            digest = self.export()
            expected = {row["name"]: row["version"] for row in json.loads(self.lock.read_bytes())["wheels"]}
            probe.return_value = json.dumps(expected).encode()
            with contextlib.redirect_stdout(io.StringIO()) as output:
                bundle.main(["import", str(self.dest), "--sha256", digest, "--venv", str(self.target),
                             "--trusted-wheels"])
            record = json.loads((self.target / bundle.READY).read_bytes())
            self.assertEqual(record, json.loads(output.getvalue()))
            self.assertEqual(record["checks"], {"linearSolve": True, "png": True, "notebookRoundTrip": False})
            self.assertEqual(probe.call_args.args[1][0], str(self.target / bundle.INTERPRETER))
            self.assertEqual(bundle.check_bundle(self.dest, digest, self.target)["action"], "check")
            probe.return_value = b'{"numpy":"2.0"}'
            with self.assertRaisesRegex(ValueError, "锁定版本"):
                bundle.check_bundle(self.dest, digest, self.target)
            with self.assertRaisesRegex(ValueError, "锁定版本"):
                bundle.import_bundle(self.dest, digest, self.root / "bad", trusted=True)
            self.assertFalse((self.root / "bad" / bundle.READY).exists())

    def test_reject_changed_platform_and_forged_metadata(self):
        with patch.object(bundle, "_resolve"):
            digest = self.export()
        lock = json.loads(self.lock.read_bytes())
        with patch.object(bundle.subprocess, "run", side_effect=AssertionError("unexpected process")):
            with patch.object(bundle, "_profile", return_value={"abi": "other"}):
                with self.assertRaisesRegex(ValueError, "ABI"):
                    bundle.verify_bundle(self.dest, digest)
            lock["wheels"][0]["version"] = "wrong"
            modified = bundle._encoded(lock)
            self.lock.write_bytes(modified)
            with self.assertRaisesRegex(ValueError, "原始清单"):
                bundle.verify_bundle(self.dest, hashlib.sha256(modified).hexdigest())

    def test_snapshot_rejects_non_wheels_and_oversize_payload(self):
        with patch.object(bundle, "MAX_BYTES", 1):
            with self.assertRaisesRegex(ValueError, "大小"):
                self.export()
        with patch.object(bundle, "MAX_WHEELS", 1):
            with self.assertRaisesRegex(ValueError, "数量"):
                self.export()
        with self.assertRaisesRegex(ValueError, "之外"):
            bundle.export_bundle(self.wheels, self.wheels / "out", trusted=True)
        (self.wheels / "numpy-1.0-py3-none-any.whl").rename(self.wheels / "fake-1.0-py3-none-any.whl")
        with self.assertRaisesRegex(ValueError, "包名"):
            self.export()

    def test_verify_only_invokes_offline_dry_run(self):
        with patch.object(bundle, "_run") as dryrun:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                bundle.main(["export", str(self.dest), "--wheels", str(self.wheels), "--trusted-wheels"])
            result = json.loads(output.getvalue())
            self.assertEqual(result["action"], "export")
            self.assertFalse(result["notebook"])
            bundle.verify_bundle(self.dest, result["sha256"])
        self.assertEqual(dryrun.call_count, 2)
        for item in dryrun.call_args_list:
            args = item.args[1]
            self.assertIn("--dry-run", args)
            self.assertIn("--ignore-installed", args)
            self.assertIn("--disable-pip-version-check", args)
            self.assertIn("--no-index", args)
            self.assertIn("--require-hashes", args)
            self.assertIn("--only-binary=:all:", args)
            self.assertIn("--find-links=.", args)
