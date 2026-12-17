"""Real, disposable local files. No installation, configured environment, network or launcher."""
import base64
import csv
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipUnless
import zipfile

from release.desktop import local_setup as setup
from release.desktop import upgrade_preflight as checks


def wheel(path, data):
    entries = dict(data)
    receipt = "sciauto-1.0.0.dist-info/RECORD"
    rows = io.StringIO()
    writer = csv.writer(rows)
    for name, raw in entries.items():
        token = base64.urlsafe_b64encode(sha256(raw).digest()).decode().rstrip("=")
        writer.writerow([name, "sha256="+token, len(raw)])
    writer.writerow([receipt, "", ""])
    entries[receipt] = rows.getvalue().encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, raw in entries.items():
            archive.writestr(name, raw)
    return entries


def inventory(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, setup.sha256_file(p) if p.is_file() else None)
            for p in root.rglob("*")}


class SyntheticEnvironment(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / "隔离 测试"
        self.folder = self.home / "venv"
        self.lib = self.folder / "Lib/site-packages"
        self.bin = self.folder / "Scripts"
        self.python = self.bin / "python.exe"
        self.lib.mkdir(parents=True)
        self.bin.mkdir()
        self.python.write_bytes(b"not executable")
        (self.folder/"pyvenv.cfg").write_text("synthetic")
        self.old = self.home / "old"
        self.new = self.home / "candidate"
        self.prior = self.make_runtime(self.old, "a", {"frontend/main.py":b"v1", "docker/outdated.py":b"v1"})
        self.next = self.make_runtime(self.new, "b", {"frontend/main.py":b"v2", "docker/core.py":b"new"})
        self.state = self.home / "state"
        self.state.mkdir()
        self.projects = self.home / "projects"
        self.projects.mkdir()
        self.db_path = self.projects / "Example/.sciauto/project.sqlite3"
        self.db_path.parent.mkdir(parents=True)
        self.sql("CREATE TABLE jobs(status TEXT)")
        self.profile = self.state / "setup-profile.json"
        self.profile.write_text(json.dumps(dict(self.prior, mode="local-python", venvDir=str(self.folder),
                                                venvPython=str(self.python), projectsDir=str(self.projects))))

    def sql(self, text, path=None):
        db=sqlite3.connect(path or self.db_path)
        try:
            db.executescript(text)
            db.commit()
        finally:
            db.close()

    def make_runtime(self, root, rev, data):
        root.mkdir()
        filename = "sciauto-1.0.0-py3-none-any.whl"
        wheel(root/filename, data)
        source = Path(setup.__file__).parent
        manifest = dict(version="1.0.0", applicationCommit=rev*40, wheel=filename,
                        wheelSHA256=setup.sha256_file(root/filename))
        for filename,key in (("local_setup.py","localSetupSHA256"),("upgrade_preflight.py","upgradePreflightSHA256")):
            if filename=="upgrade_preflight.py" and rev=="a":
                continue
            if (source/filename).is_file():
                shutil.copyfile(source/filename,root/filename)
                manifest[key]=setup.sha256_file(root/filename)
        (root/"components.json").write_text(json.dumps(manifest))
        return manifest

    def apply(self, new=False):
        path = (self.new if new else self.old)/self.prior["wheel"]
        setup._install_verified_pure_wheel_into_venv(self.python, path, self.lib, self.bin)


class RuntimeOwnership(SyntheticEnvironment):
    def test_reject_changed_or_duplicate_wheel_paths_before_touching_the_venv(self):
        self.apply()
        for bad in ["docker/AUX", "docker/bad:stream", "docker/dir./anything", "docker/.. /user"]:
            with self.subTest(path=bad), self.assertRaises(ValueError):
                setup._package_member(bad)
        path = self.new/self.next["wheel"]
        before = inventory(self.folder)
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("docker/core.py", b"unrecorded")
            archive.writestr("sciauto-1.0.0.dist-info/RECORD", b"sciauto-1.0.0.dist-info/RECORD,,\n")
        with self.assertRaises(ValueError):
            self.apply(True)
        self.assertEqual(inventory(self.folder),before)

    def test_existing_empty_user_directory_is_untouched(self):
        self.apply()
        foreign = self.lib/"docker/user_empty"
        foreign.mkdir()
        self.apply(True)
        self.assertTrue(foreign.is_dir())

    def test_foreign_file_created_during_sync_cannot_be_overwritten(self):
        self.apply()
        target = self.lib/"docker/core.py"
        original = setup._update_package_files
        def race(*args, **kwargs):
            target.write_bytes(b"USER")
            original(*args, **kwargs)
        with mock.patch.object(setup, "_update_package_files", side_effect=race), self.assertRaises(ValueError):
            self.apply(True)
        self.assertEqual(target.read_bytes(), b"USER")
        self.assertEqual((self.lib/"frontend/main.py").read_bytes(), b"v1")

    def test_legacy_index_cannot_authorize_overwriting_a_newer_local_edit(self):
        for path, content in ((self.old, b"v1"), (self.new,b"v2")):
            with zipfile.ZipFile(path/self.prior["wheel"], "w") as archive:
                archive.writestr("frontend/main.py", content)
        self.apply()
        (self.lib/"frontend/main.py").write_bytes(b"USER")
        before = inventory(self.folder)
        with self.assertRaises(ValueError):
            self.apply(True)
        self.assertEqual(inventory(self.folder),before)

    def test_legacy_same_release_repair_keeps_a_copy_of_the_local_change(self):
        with zipfile.ZipFile(self.old/self.prior["wheel"], "w") as archive:
            archive.writestr("frontend/main.py", b"v1")
        self.apply()
        (self.lib/"frontend/main.py").write_bytes(b"USER")
        self.apply()
        self.assertEqual((self.lib/"frontend/main.py").read_bytes(), b"v1")
        self.assertTrue(any(p.is_file() and p.read_bytes()==b"USER" for p in self.folder.rglob("*")))

    def test_unknown_or_locally_edited_runtime_files_never_disappear(self):
        self.apply()
        for name in ["docker/foreign.py", "docker/core.py", "frontend/main.py", "docker/outdated.py"]:
            target = self.lib/name
            old = target.read_bytes() if target.exists() else None
            target.write_bytes(b"USER FILE")
            before = inventory(self.folder)
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.apply(True)
                self.assertEqual(inventory(self.folder),before)
            if old is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(old)

    def test_verified_update_retires_owned_files_and_preserves_unrelated_packages(self):
        self.apply()
        external = self.lib/"other.py"
        external.write_bytes(b"other")
        self.apply(True)
        self.assertFalse((self.lib/"docker/outdated.py").exists())
        self.assertEqual((self.lib/"frontend/main.py").read_bytes(), b"v2")
        self.assertEqual(external.read_bytes(),b"other")
        before = inventory(self.folder)
        self.apply(True)
        self.assertEqual(before, inventory(self.folder))

    def test_wrapper_drift_and_broken_old_record_are_blocked_before_any_write(self):
        self.apply()
        for target in [next(self.bin.glob("sciauto-workbench*")), next(self.lib.glob("*.dist-info/RECORD"))]:
            old = target.read_bytes()
            target.write_bytes(b"private content")
            before = inventory(self.folder)
            with self.subTest(path=target.name):
                with self.assertRaises(ValueError):
                    self.apply(True)
                self.assertEqual(before, inventory(self.folder))
            target.write_bytes(old)


class Preflight(SyntheticEnvironment):
    def setUp(self):
        super().setUp()
        self.apply()

    def run_cli(self, expected=0, *extra):
        before = inventory(self.home)
        result = subprocess.run([sys.executable, "-IB", "-X", "utf8", self.new/"local_setup.py",
                                 "preflight-upgrade", "--runtime", self.new, "--state", self.state,
                                 "--current-runtime", self.old, *extra], capture_output=True, timeout=20)
        self.assertEqual(result.returncode, expected, (result.stdout,result.stderr))
        self.assertEqual(inventory(self.home),before)
        self.assertFalse(result.stderr)
        self.assertNotIn(str(self.home).encode(),result.stdout)
        payload = json.loads(result.stdout)
        self.assertIs(payload["ok"], expected == 0)
        return payload

    def test_cli_is_read_only_and_distinguishes_releases_with_the_same_version(self):
        report = self.run_cli()
        self.assertEqual(report["blocked"],False)
        self.assertEqual(report["current"]["applicationCommit"],"a"*40)
        self.assertEqual(report["candidate"]["applicationCommit"],"b"*40)
        self.assertEqual(report["checks"]["activity"]["projects"],1)
        self.assertGreater(report["checks"]["disk"]["requiredBytes"],0)

    def test_cli_checks_tampering_before_loading_the_module(self):
        (self.new/"upgrade_preflight.py").write_text("raise AssertionError('must not load')")
        self.assertEqual(self.run_cli(2)["blockers"],["preflight_integrity"])

    def test_placeholder_candidate_commit_blocks_upgrade(self):
        (self.new/"components.json").write_text(json.dumps(dict(self.next,applicationCommit="0"*40)))
        self.assertIn("candidate_integrity",self.run_cli(2)["blockers"])

    def test_process_receipt_and_active_jobs_are_independent_blockers(self):
        setup._record_process(self.state/"local-server.json", os.getpid())
        self.sql("INSERT INTO jobs VALUES('unknown'); CREATE TABLE dag_operations(state TEXT);"
                 "INSERT INTO dag_operations VALUES('accepted');")
        result = self.run_cli(2)
        self.assertIn("running_instance",result["blockers"])
        self.assertIn("active_tasks",result["blockers"])
        self.assertEqual(result["checks"]["activity"]["active"],2)

    def test_unknown_venv_and_damaged_wheel_both_block(self):
        (self.lib/"docker/custom.py").write_bytes(b"old")
        (self.new/self.next["wheel"]).write_bytes(b"wrong")
        blockers = self.run_cli(2)["blockers"]
        self.assertIn("candidate_integrity",blockers)
        self.assertIn("environment_conflict",blockers)

    def test_missing_module_and_forged_local_receipt_cannot_pass_with_current_runtime(self):
        (self.lib/"frontend/main.py").unlink()
        self.assertIn("environment_conflict",self.run_cli(2)["blockers"])
        receipt = self.lib/"sciauto-1.0.0.dist-info/RECORD"
        rows = receipt.read_bytes().splitlines(keepends=True)
        receipt.write_bytes(b"".join(rows[1:]))
        self.assertIn("environment_conflict",self.run_cli(2)["blockers"])

    def test_consistent_but_wrong_version_environment_fails_against_current_wheel(self):
        self.apply(True)
        self.assertIn("environment_conflict",self.run_cli(2)["blockers"])

    @skipUnless(os.name=="nt","Windows desktop auto-update")
    def test_new_profile_binds_record_and_detects_a_later_mismatched_venv(self):
        layout = self.folder, self.lib, self.bin
        with mock.patch.object(setup,"__file__",str(self.new/"local_setup.py")), \
             mock.patch.object(setup,"_prepare_venv",return_value=layout):
            data = setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state,
                                                    base_python=self.python, projects_dir=self.projects)
        receipt = self.lib/"sciauto-1.0.0.dist-info/RECORD"
        self.assertEqual(data["installedRecordSHA256"], setup.sha256_file(receipt))
        self.assertEqual(json.loads(self.profile.read_bytes()),data)
        self.apply()
        args = mock.Mock(runtime=self.new, state=self.state, projects_dir=self.projects, current_runtime=None)
        self.assertIn("environment_conflict", checks.inspect_upgrade(setup,args)["blockers"])

    def test_stale_record_digest_blocks_even_without_an_old_wheel(self):
        data=json.loads(self.profile.read_bytes())
        data["installedRecordSHA256"]="0"*64
        self.profile.write_text(json.dumps(data))
        args=mock.Mock(runtime=self.new, state=self.state, projects_dir=self.projects,current_runtime=None)
        self.assertIn("environment_conflict",checks.inspect_upgrade(setup,args)["blockers"])

    def test_scheduled_automation_and_missing_process_identity_block(self):
        path = self.projects/".sciauto-control/automations.sqlite3"
        path.parent.mkdir()
        self.sql("CREATE TABLE automations(enabled INTEGER, schedule_kind TEXT);"
                 "INSERT INTO automations VALUES(1,'interval'),(1,'manual'),(0,'interval');",path)
        (self.state/"host-pair-daemon.json").write_text(json.dumps(dict(pid=os.getpid(),started="stale")))
        report=self.run_cli(2)
        self.assertEqual(report["checks"]["activity"]["scheduledOrRunning"],1)
        self.assertIn("instance_unknown",report["blockers"])
        self.assertIn("active_tasks",report["blockers"])

    def test_unresolved_research_and_image_work_is_not_idle(self):
        self.sql("""CREATE TABLE image_jobs(state TEXT); INSERT INTO image_jobs VALUES('unknown');
                     CREATE TABLE research_joins(status TEXT); INSERT INTO research_joins VALUES('pending');
                     CREATE TABLE finished_research(id TEXT); INSERT INTO finished_research VALUES('pending');
                     CREATE TABLE research_goals(state TEXT);
                     INSERT INTO research_goals VALUES('{"status":"resume"}'), ('{"status":"ready"}'),
                        ('{"status":"running"}'), ('{"status":"unknown"}'), ('{"status":"complete"}');""")
        result=self.run_cli(2)
        self.assertEqual(result["checks"]["activity"]["projectTasks"],7)

    @skipUnless(os.name=="nt","Windows desktop auto-update")
    def test_auto_reconfiguration_blocks_before_provisioning_and_same_version_still_opens(self):
        self.sql("INSERT INTO jobs VALUES('queued')")
        data=json.loads(self.profile.read_bytes())
        data.update(basePython=str(self.python))
        self.profile.write_text(json.dumps(data))
        before=inventory(self.home)
        with mock.patch.object(setup,"__file__",str(self.new/"local_setup.py")), \
             mock.patch.object(setup,"_prepare_venv",side_effect=AssertionError("must not reach setup")):
            self.assertEqual(setup._python_profile(self.old,self.state,None),data)
            with self.assertRaisesRegex(RuntimeError,"active_tasks"):
                setup._python_profile(self.new,self.state,None)
            self.assertEqual(inventory(self.home),before)
            shutil.copyfile(self.old/self.prior["wheel"],self.new/self.next["wheel"])
            (self.new/"components.json").write_text(json.dumps(dict(self.next,wheelSHA256=self.prior["wheelSHA256"])))
            before=inventory(self.home)
            with self.assertRaisesRegex(RuntimeError,"active_tasks"):
                setup._python_profile(self.new,self.state,None)
            self.assertEqual(inventory(self.home),before)

    @skipUnless(os.name=="nt","Windows desktop auto-update")
    def test_verified_auto_upgrade_reaches_preparation_only_after_active_tasks_clear(self):
        with mock.patch.object(setup,"__file__",str(self.new/"local_setup.py")), \
             mock.patch.object(setup,"_prepare_venv",side_effect=InterruptedError("synthetic boundary")):
            with self.assertRaisesRegex(InterruptedError,"synthetic boundary"):
                setup.provision_local_python_env(runtime_dir=self.new,state_dir=self.state,base_python=self.python)
            (self.lib/"docker/custom.py").write_bytes(b"owner")
            with self.assertRaisesRegex(RuntimeError,"environment_conflict"):
                setup.provision_local_python_env(runtime_dir=self.new,state_dir=self.state,base_python=self.python)


    def test_sidecars_and_missing_library_cannot_be_used_as_idle_evidence(self):
        Path(str(self.db_path)+"-wal").write_bytes(b"pending")
        self.assertIn("activity_unknown",self.run_cli(2)["blockers"])
        self.assertIn("current_profile",self.run_cli(2,"--projects-dir",self.home)["blockers"])

    def test_invalid_or_replaced_profile_is_not_a_matching_runtime(self):
        data=json.loads(self.profile.read_bytes())
        data["applicationCommit"]="9"*40
        self.profile.write_text(json.dumps(data))
        self.assertIn("current_mismatch", self.run_cli(2)["blockers"])
        self.profile.write_text("[]")
        self.assertIn("current_profile",self.run_cli(2)["blockers"])

    def test_tampered_trial_helper_and_missing_verified_bootstrap_fail(self):
        (self.new/"trial_server.py").write_bytes(b"fake")
        (self.new/"components.json").write_text(json.dumps(dict(self.next,trialServerSHA256="0"*64)))
        self.assertIn("candidate_integrity",self.run_cli(2)["blockers"])
        (self.new/"local_setup.py").write_bytes((self.new/"local_setup.py").read_bytes()+b"\n")
        self.assertIn("preflight_integrity",self.run_cli(2)["blockers"])

    def test_same_volume_sums_disk_demand_and_blocks_low_space(self):
        args=mock.Mock(state=self.state,projects_dir=self.projects,runtime=self.new,current_runtime=self.old)
        with mock.patch.object(checks.shutil,"disk_usage",return_value=mock.Mock(free=1)):
            report=checks.inspect_upgrade(setup,args)
        disk=report["checks"]["disk"]
        self.assertIn("disk_space",report["blockers"])
        self.assertEqual(len(disk["volumes"]),1)
        self.assertGreater(disk["requiredBytes"],(self.new/"local_setup.py").stat().st_size)
