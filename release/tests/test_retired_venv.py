"""Only newly created, verified Windows environments can acquire an ownership receipt."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import mock, skipUnless

from release.tests import test_environment_recovery as recovery
from release.tests.test_upgrade_preflight import SyntheticEnvironment, inventory, setup


@skipUnless(os.name == "nt", "Windows recovered Python environments")
class RetiredVenv(SyntheticEnvironment):
    configure = recovery.Recovery.configure
    offer = recovery.Recovery.offer

    def make_runtime(self, root, rev, data):
        return super().make_runtime(root, rev, {**data, "frontend/main.py": b"answer = 42\n"})

    def setUp(self):
        super().setUp()
        self.apply(new=True)
        self.saved = dict(json.loads(self.profile.read_bytes()), **self.next,
                          basePython=sys.executable, managedVenv=True)
        self.profile.write_text(json.dumps(self.saved), encoding="utf8")
        self.old_files = inventory(self.folder)
        self.index = self.state / "python-ownership"
        self.marker = self.state / "reinstall-python.json"
        self.marker.write_text(json.dumps(dict(schemaVersion=1, profileSHA256=setup.sha256_file(self.profile))),
                               encoding="utf8")
        self.enterContext(mock.patch.object(setup, "__file__", str(self.new / "local_setup.py")))

    def replace_env(self):
        token = self.offer()["recoveryId"]
        result = setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state,
                                                  recovery_id=token, base_python=Path(sys.executable))
        self.assertEqual(json.loads(self.profile.read_bytes()), result)
        self.assertEqual(inventory(self.folder), self.old_files)
        return Path(result["venvDir"])

    def test_receipt(self):
        root = self.replace_env()
        self.assertRegex(root.name, "^venv-[a-f0-9]{16}$")
        self.assertRegex(root.parent.name, "^python-recovered-[a-z0-9_]{8}$")
        self.assertEqual(root.parent.parent, self.state)
        receipt = self.index / (root.parent.name + ".json")
        self.assertTrue(receipt.is_file(), "missing receipt for the new environment")
        self.assertEqual(list(self.index.iterdir()), [receipt])
        raw = receipt.read_bytes()
        created = json.loads(raw)["createdAt"]
        self.assertRegex(created, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        # Check an ordinary import under the same no-bytecode option as the desktop launcher.
        subprocess.run([root / "Scripts/python.exe", "-IB", "-c", "import frontend.main as m; assert m.answer == 42"],
                       check=True, timeout=10, cwd=root)
        self.assertFalse(list(root.rglob("__pycache__")))
        paths = {p.relative_to(root).as_posix(): p for p in root.rglob("*")}
        expected = dict(schemaVersion=1, state=str(self.state), kind="sciauto-recovered-python",
                        createdAt=created, root=root.parent.name, venv=root.name,
                        directories=sorted(key for key, p in paths.items() if p.is_dir()),
                        files=[dict(path=key, size=p.stat().st_size, sha256=setup.sha256_file(p))
                               for key, p in sorted(paths.items()) if p.is_file()])
        self.assertIn("Include", expected["directories"])
        self.assertEqual(raw, (json.dumps(expected, sort_keys=True, ensure_ascii=False,
                                          separators=(",", ":")) + "\n").encode())

    def test_reconfigure_never_adopts_an_existing_directory(self):
        root = self.replace_env()
        receipt = self.index / (root.parent.name + ".json")
        receipt.rename(self.home / "detached")
        (root / "private.txt").write_bytes(b"do not claim")
        result = setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state,
                                                 venv_dir=root, base_python=Path(sys.executable))
        self.assertEqual(Path(result["venvDir"]), root)
        self.assertFalse(receipt.exists())

    def test_receipt_failure_never_blocks_configuration(self):
        self.index.write_bytes(b"belongs to the user")
        self.assertTrue(self.replace_env().is_dir())
        self.assertEqual(self.index.read_bytes(), b"belongs to the user")
        self.assertFalse(self.marker.exists())

    def test_existing_target_is_not_adopted(self):
        original = setup._recovery_target

        def competing_target(*args):
            target = original(*args)
            target.mkdir()
            return target

        with mock.patch.object(setup, "_recovery_target", competing_target), \
                self.assertRaises((ValueError, RuntimeError, OSError)):
            self.replace_env()
        self.assertFalse(self.index.exists())
        self.assertTrue(self.marker.exists())
        self.assertEqual(json.loads(self.profile.read_bytes()), self.saved)

    def test_foreign_files_are_never_inventoried_as_ours(self):
        self._inject(lambda root: (root / "private.txt").write_text("mine"))

    def test_empty_directory_is_preserved(self):
        self._inject(lambda root: (root / "Lib/site-packages/extra").mkdir())

    def test_modified_activation_script_is_not_claimed(self):
        self._inject(lambda root: (root / "Scripts/activate").write_bytes(b"manual edit"))

    def test_hard_link_disqualifies_the_entire_environment(self):
        self._inject(lambda root: os.link(root / "Scripts/activate", self.home / "linked"))

    def test_linked_required_file_blocks_configuration_before_receipt(self):
        with self.assertRaisesRegex(RuntimeError, "replacement_integrity"):
            self._inject(lambda root: os.link(root / "pyvenv.cfg", self.home / "linked"))
        self.assertEqual(json.loads(self.profile.read_bytes()), self.saved)
        self.assertFalse(self.index.exists())

    def test_earlier_receipt_is_not_overwritten(self):
        self.index.mkdir()
        original = setup._fresh_recovery_directory

        def collision(*args):
            parent = original(*args)
            (self.index / (parent.name + ".json")).write_bytes(b"preserve")
            return parent

        with mock.patch.object(setup, "_fresh_recovery_directory", collision):
            root = self.replace_env()
        self.assertEqual((self.index / (root.parent.name + ".json")).read_bytes(), b"preserve")

    def test_external_state_cannot_claim_an_environment_created_elsewhere(self):
        other = self.home / "unrelated"
        other.mkdir()
        original = setup._publish_ownership

        def redirected(state, fresh, profile):
            original(other, fresh, profile)

        with mock.patch.object(setup, "_publish_ownership", redirected):
            self.replace_env()
        self.assertFalse(list(other.iterdir()))

    def test_fish_requires_the_interpreters_rendered_template(self):
        import venv
        root = self.home / "sample venv"
        scripts = root / "Scripts"
        scripts.mkdir(parents=True)
        template = self.home / "stdlib/scripts/common/activate.fish"
        template.parent.mkdir(parents=True)
        template.write_bytes(b"set name __VENV_DIR__\r\n")
        name = Path("Scripts/activate.fish")
        script = root / name
        import shlex
        value = "set name " + shlex.quote(str(root)) + "\r\n"
        script.write_bytes(value.encode())
        with mock.patch.object(venv, "__file__", str(self.home / "stdlib/__init__.py")):
            self.assertEqual(setup._venv_scaffold(root).get(name), setup.sha256_file(script))
            script.write_bytes(b"manually changed")
            self.assertNotIn(name, setup._venv_scaffold(root))

    def test_unknown_shell_script_injected_during_creation_is_not_claimed(self):
        original = setup._prepare_venv

        def with_user_script(*args):
            layout = original(*args)
            (layout[2] / "activate.fish").write_bytes(b"foreign script")
            return layout

        with mock.patch.object(setup, "_prepare_venv", with_user_script):
            self.replace_env()
        self.assertFalse(list(self.index.glob("*.json")))

    def _inject(self, change):
        original = setup._install_verified_pure_wheel_into_venv

        def edited(*args, **kwargs):
            result = original(*args, **kwargs)
            change(args[0].parent.parent)
            return result

        with mock.patch.object(setup, "_install_verified_pure_wheel_into_venv", edited):
            self.assertTrue(self.replace_env().is_dir())
        self.assertFalse(list(self.index.glob("*.json")))

    def test_failed_publication_creates_no_receipt(self):
        original = setup._write_if_changed

        def locked(path, *args, **kwargs):
            if path == self.profile:
                raise PermissionError("synthetic lock")
            return original(path, *args, **kwargs)

        with mock.patch.object(setup, "_write_if_changed", locked), self.assertRaises(PermissionError):
            self.replace_env()
        self.assertFalse(self.index.exists())
        self.assertTrue(self.marker.exists())
        self.assertEqual(json.loads(self.profile.read_bytes()), self.saved)

    def test_inventory_requires_both_exact_structure_and_bytes(self):
        (self.folder / "Include").mkdir()
        approved = {p.relative_to(self.folder): setup.sha256_file(p)
                    for p in self.folder.rglob("*") if p.is_file()}
        dirs, items = setup._ownership_inventory(self.folder, approved)
        self.assertIn("Include", dirs)
        self.assertEqual({Path(row["path"]): row["sha256"] for row in items}, approved)
        self.python.write_bytes(b"manual change")
        with self.assertRaises(ValueError):
            setup._ownership_inventory(self.folder, approved)
        self.python.write_bytes(b"not executable")
        (self.folder / "extra").mkdir()
        with self.assertRaises(ValueError):
            setup._ownership_inventory(self.folder, approved)
