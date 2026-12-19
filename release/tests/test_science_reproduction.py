"""Synthetic wheel kit. Only a read-only compare runs the real offline pip resolver."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch
import zipfile

from release.desktop import science_bundle as science
from release.tests import test_desktop_science as fixture
from release.tests.test_science_bundle import wheel


class Reproduction(TestCase):
    command = fixture.DesktopScience.command

    def setUp(self):
        self.versions = dict.fromkeys(science.SCIENCE, "1.0")
        fixture.DesktopScience.setUp(self)
        self.lock = self.root / "分享的依赖.json"
        self.other = self.root / "另一台机器"
        self.other.mkdir()

    def fake_child(self, folder, command, phase):
        if "-c" in command:
            return json.dumps(self.versions if self.probe_works else {}).encode()
        return fixture.DesktopScience.fake_child(self, folder, command, phase)

    def call(self, op, *extra, state=None, ok=True):
        args = ["desktop", op, "--state", str(state or self.state)]
        if op not in ("check", "activate"):
            args.extend(["--lock-file", str(self.lock)])
        args.extend(map(str, extra))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                science.main(args)
                code = 0
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, 0 if ok else 1, (out.getvalue(), err.getvalue()))
        result = json.loads(out.getvalue())
        self.assertEqual((result["ok"], result["action"]), (ok, op))
        self.assertNotIn(str(self.root), json.dumps(result, ensure_ascii=False) + err.getvalue())
        self.assertNotIn("private-token", out.getvalue() + err.getvalue())
        self.assertNotRegex(result["message"] + err.getvalue(), r"SHA|摘要|哈希|[a-f0-9]{64}")
        return result

    def export(self):
        self.command("import")
        return self.call("export-lock", "--sha256", self.digest)

    def compare(self, **kwargs):
        return self.call("compare-lock", "--bundle", self.kit, "--verification-file", self.proof, **kwargs)

    def reproduce(self, checked, *, consent=True, **kwargs):
        options = ["--trusted-wheels"] if consent else []
        return self.call("reproduce", "--bundle", self.kit, "--verification-file", self.proof,
                         "--expected-sha256", checked["bundleSha256"], "--expected-lock-sha256",
                         checked["lockSha256"], *options, **kwargs)

    def test_export_rechecks_the_candidate_and_transfers_only_public_fields(self):
        with patch.dict(os.environ, API_KEY="private-token", PIP_INDEX_URL="https://private-token@invalid/"):
            result = self.export()
        self.assertEqual(result["candidateSha256"], self.digest)
        raw = self.lock.read_bytes()
        self.assertEqual(result["lockSha256"], hashlib.sha256(raw).hexdigest())
        self.assertNotIn(b"private-token", raw)
        self.assertNotIn(b".whl", raw)
        data = json.loads(raw)
        self.assertEqual(set(data), {"kind", "schemaVersion", "profile", "notebook", "manifestSHA256", "packages"})
        self.assertEqual(data["profile"], science._profile())
        self.assertEqual(data["manifestSHA256"], self.digest)
        self.assertEqual([r["name"] for r in data["packages"]], sorted(science.SCIENCE))
        for row in data["packages"]:
            self.assertEqual(set(row), {"name", "version", "sha256"})
        self.assertNotIn(str(self.root), json.dumps(data, ensure_ascii=False))
        self.call("export-lock", "--sha256", self.digest, ok=False)
        self.assertEqual(self.lock.read_bytes(), raw)
        self.lock = self.root / "没有写入.json"
        self.call("export-lock", "--sha256", "0" * 64, ok=False)
        self.probe_works = False
        self.call("export-lock", "--sha256", self.digest, ok=False)
        self.assertFalse(self.lock.exists())

    def test_compare_on_other_machine_is_read_only_and_requires_separate_trust(self):
        self.export()
        with patch.object(science, "_run", side_effect=AssertionError("local interpreter launched")):
            local = self.call("compare-lock")
            self.assertEqual((local["candidateMatch"], local["activeMatch"]), ("match", "missing"))
            missing = self.call("compare-lock", state=self.other)
            self.assertEqual((missing["candidateMatch"], missing["bundleMatch"]), ("missing", "missing"))
            self.assertFalse(missing["canReproduce"])
            denied = self.call("compare-lock", "--bundle", self.kit, state=self.other, ok=False)
            self.assertEqual(denied["errorCode"], "verification_required")
            self.call("compare-lock", "--bundle", self.kit, "--verification-file", self.lock,
                      state=self.other, ok=False)
        checked = self.compare(state=self.other)
        self.assertEqual(checked["bundleMatch"], "match")
        self.assertEqual(checked["bundleSha256"], self.digest)
        self.assertTrue(checked["compatible"] and checked["canReproduce"])
        self.assertEqual(checked["trustSource"], "file")
        self.assertFalse(list(self.other.iterdir()))
        self.assertEqual(len(self.installations), 1)

    def test_real_standalone_cli_resolves_without_install_or_loading_wheel_code(self):
        self.export()
        args = [sys.executable, "-IB", "-X", "utf8", science.__file__, "desktop", "compare-lock",
                "--state", self.other, "--lock-file", self.lock, "--bundle", self.kit,
                "--verification-file", self.proof]
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE")
               if k in os.environ}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), TEMP=str(self.root), TMP=str(self.root),
                   TMPDIR=str(self.root), PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1")
        result = subprocess.run(args, env=env, cwd=self.root, capture_output=True, timeout=60, encoding="utf8")
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertIn("离线依赖预检", result.stderr)
        self.assertTrue(json.loads(result.stdout)["canReproduce"])
        self.assertFalse(list(self.other.iterdir()))

    def test_export_does_not_contaminate_other_protected_content(self):
        self.command("import")
        frozen = self.root / "冷备"
        (frozen / "payload").mkdir(parents=True)
        (frozen / "manifest.json").write_bytes(b"{}")
        for folder in (self.state, self.installations[-1], self.kit, frozen, frozen / "payload"):
            with self.subTest(folder=folder):
                self.lock = folder / "do-not-create.json"
                self.call("export-lock", "--sha256", self.digest, ok=False)
                self.assertFalse(self.lock.exists())

    def test_control_metadata_and_external_venvs_are_not_export_targets(self):
        self.command("import")
        project = self.root / "普通工程"
        external = self.root / "外部环境"
        external.mkdir()
        (external / "pyvenv.cfg").write_bytes(b"independent")
        for parent in (project / ".sciauto" / "workflows", project / ".SCIAUTO", external / "Scripts"):
            parent.mkdir(exist_ok=True, parents=True)
            self.lock = parent / "deps.json"
            with self.subTest(parent=parent):
                self.call("export-lock", "--sha256", self.digest, ok=False)
                self.assertFalse(self.lock.exists())
        self.lock = project / "deps.json"
        self.call("export-lock", "--sha256", self.digest)
        self.assertTrue(self.lock.is_file())

    def test_identical_package_reimport_cannot_retarget_a_stale_window(self):
        self.assertEqual(self.command("status")["candidateId"], "")
        initial = self.command("import")
        self.command("activate")  # Older CLI without an ID still works.
        original = (self.state / science._ACTIVE).read_bytes()
        newer = self.command("import")
        self.assertEqual(initial["candidateSha256"], newer["candidateSha256"])
        self.assertNotEqual(initial["candidateId"], newer["candidateId"])
        self.assertEqual(newer["candidateId"], self.installations[-1].name)
        options = ("--sha256", self.digest, "--expected-candidate-id")
        with patch.object(science, "_run", side_effect=AssertionError("wrong candidate ran")):
            for op in ("check", "activate", "export-lock"):
                with self.subTest(op=op):
                    self.call(op, *options, initial["candidateId"], ok=False)
        self.assertEqual((self.state / science._ACTIVE).read_bytes(), original)
        self.assertFalse(self.lock.exists())
        for op in ("check", "export-lock", "activate"):
            result = self.call(op, *options, newer["candidateId"])
            self.assertEqual(result["candidateId"], newer["candidateId"])
        self.assertTrue(result["selected"])

    def test_candidate_replaced_during_probe_is_not_activated(self):
        self.command("import")
        first = science._pointer(self.state, science._CANDIDATE)
        current = self.command("import")
        original = science._probe

        def changed(*args):
            result = original(*args)
            science._save_pointer(self.state, science._CANDIDATE, first)
            return result

        with patch.object(science, "_probe", changed):
            self.call("activate", "--sha256", self.digest, "--expected-candidate-id",
                      current["candidateId"], ok=False)
        self.assertFalse((self.state / science._ACTIVE).exists())
        self.assertEqual(self.command("status")["candidateId"], first["id"])

    def test_same_versions_with_different_wheel_bytes_do_not_match(self):
        self.export()
        with patch.object(science, "BUILTIN_MANIFESTS", {self.digest}):
            reply = self.call("compare-lock", "--bundle", self.kit)
            self.assertTrue(reply["canReproduce"])
            self.assertEqual(reply["trustSource"], "builtin")
        with zipfile.ZipFile(next(self.source.glob("*.whl")), mode="a") as z:
            z.writestr("extra.txt", "different wheel")
        self.kit = self.root / "second"
        second = science.export_bundle(self.source, self.kit, trusted=True)
        self.proof = self.root / "second.science-trust.json"
        reply = self.compare()
        self.assertEqual(reply["bundleSha256"], second["sha256"])
        self.assertEqual(reply["bundleDiff"], dict(missing=0, extra=0, version=0, artifact=1))
        self.assertFalse(reply["canReproduce"])
        self.reproduce(reply, ok=False)
        self.assertEqual(len(self.installations), 1)

    def test_broken_active_record_does_not_hide_a_valid_replacement(self):
        self.export()
        self.command("activate")
        (self.installations[-1] / science.INTERPRETER).write_bytes(b"altered launcher")
        checked = self.compare()
        self.assertEqual((checked["activeMatch"], checked["candidateMatch"]), ("broken", "broken"))
        self.assertTrue(checked["canReproduce"])
        result = self.reproduce(checked)
        self.assertTrue(result["installed"])
        self.assertFalse(result["selected"] or result["active"])
        self.assertIn("新环境", result["message"])

    def test_confirmed_reproduction_creates_an_isolated_candidate_only(self):
        self.export()
        self.command("activate")
        active = self.state / science._ACTIVE
        original = active.read_bytes()
        checked = self.compare()
        self.reproduce(checked, consent=False, ok=False)
        self.reproduce(dict(checked, lockSha256="0"*64), ok=False)
        self.reproduce(dict(checked, bundleSha256="0"*64), ok=False)
        self.assertEqual(len(self.installations), 1)
        result = self.reproduce(checked)
        self.assertTrue(result["installed"] and result["active"])
        self.assertFalse(result["selected"])
        self.assertEqual((result["candidateSha256"], result["bundleSha256"]), (self.digest, self.digest))
        self.assertEqual(result["lockSha256"], checked["lockSha256"])
        self.assertNotEqual(*self.installations)
        self.assertEqual(active.read_bytes(), original)
        self.assertTrue(result["checks"]["linearSolve"] and result["checks"]["png"])
        remote = self.reproduce(self.compare(state=self.other), state=self.other)
        self.assertFalse(remote["selected"] or remote["active"])
        self.assertFalse((self.other / science._ACTIVE).exists())

    def test_replaced_files_and_failed_checks_never_publish(self):
        self.export()
        checked = self.compare(state=self.other)
        original = self.lock.read_bytes()
        data = json.loads(original)
        data["packages"][0]["version"] = "2.0"
        self.lock.write_bytes(science._encoded(data))
        changed = self.compare(state=self.other)
        self.assertEqual(changed["bundleDiff"]["version"], 1)
        self.assertFalse(changed["canReproduce"])
        self.reproduce(checked, state=self.other, ok=False)
        self.reproduce(changed, state=self.other, ok=False)
        self.lock.write_bytes(original)
        self.assertEqual(len(self.installations), 1)
        self.probe_works = False
        self.reproduce(checked, state=self.other, ok=False)
        self.assertFalse((self.installations[-1] / science.READY).exists())
        next(self.kit.glob("*.whl")).write_bytes(b"changed")
        self.reproduce(checked, state=self.other, ok=False)
        self.assertFalse((self.other / science._CANDIDATE).exists())
        self.assertFalse((self.other / science._ACTIVE).exists())

    def test_malformed_documents_and_wrong_platform_are_not_importable(self):
        self.export()
        original = json.loads(self.lock.read_bytes())
        altered = dict(original, profile=dict(original["profile"], platform="elsewhere"))
        self.lock.write_bytes(science._encoded(altered))
        checked = self.compare()
        self.assertFalse(checked["compatible"] or checked["canReproduce"])
        self.reproduce(checked, ok=False)
        rows = original["packages"]
        for invalid in (dict(original, schemaVersion=True), dict(original, packages=rows + rows),
                        dict(original, packages=rows[1:]), dict(original, token="private-token"),
                        dict(original, profile=dict(original["profile"], platform="C:/private-token")),
                        dict(original, packages=[dict(rows[0], version="file://private-token"), *rows[1:]])):
            self.lock.write_bytes(science._encoded(invalid))
            self.call("compare-lock", ok=False)
        self.assertEqual(len(self.installations), 1)

    def test_notebook_and_package_difference_counts_are_not_silently_downgraded(self):
        self.export()
        self.command("activate")
        original = self.lock
        for name in science.NOTEBOOK:
            wheel(self.source, name.replace("-", "_"))
            self.versions[name] = "1.0"
        self.kit = self.root / "notebook"
        self.digest = science.export_bundle(self.source, self.kit, trusted=True, notebook=True)["sha256"]
        self.proof = self.root / "notebook.science-trust.json"
        different = self.compare()
        self.assertEqual(different["bundleDiff"]["extra"], 3)
        self.assertFalse(different["canReproduce"])
        self.lock = self.root / "notebook.json"
        self.assertTrue(self.export()["notebook"])
        checked = self.compare()
        self.assertEqual((checked["activeMatch"], checked["candidateMatch"]), ("different", "match"))
        self.assertEqual(checked["activeDiff"]["missing"], 3)
        self.assertTrue(self.reproduce(checked)["checks"]["notebookRoundTrip"])
        self.lock = original
        with patch.dict(os.environ, SCIAUTO_PYTHON="outside"):
            self.assertEqual(self.call("compare-lock")["activeMatch"], "overridden")
